# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
# SPDX-License-Identifier: Apache-2.0

"""Creduent cryptographic agent identity verification middleware for AG2.

Implements the MiddlewareFactory pattern: ``CreduentAgentMiddleware`` holds
long-lived verification configuration, TTL cache, and decision history, and
creates per-turn ``_CreduentPerTurn`` instances that enforce cryptographic
identity checks on agent turns and tool executions.
"""

import asyncio
import importlib
import inspect
import json
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ag2.annotations import Context
    from ag2.events import BaseEvent, ToolCallEvent
    from ag2.middleware.base import AgentTurn, ToolExecution

from ag2.events import ModelMessage, ModelResponse, ToolErrorEvent
from ag2.middleware import BaseMiddleware
from ag2.middleware.base import ToolResultType
from ag2.utils import AGENT_CONTEXT_DEPENDENCY_KEY

from .types import CreduentDecision, VerificationMode


def _default_verify(agent_uri: str, timeout: float) -> Any:
    """Invoke ``creduent.verify.verify`` lazily so the base package needs no extra."""
    try:
        verify_mod = importlib.import_module("creduent.verify")
    except ImportError as exc:
        raise ImportError("creduent is not installed. Install it with: pip install 'ag2-extensions[creduent]'") from exc

    verify_fn = verify_mod.verify
    sig = inspect.signature(verify_fn)
    if "timeout" in sig.parameters:
        return verify_fn(agent_uri, timeout=timeout)
    return verify_fn(agent_uri)


def _normalize_result(raw: Any) -> tuple[bool, str | None, dict[str, Any]]:
    """Normalize a verification result object, dict, or bool into (valid, error, details)."""
    if isinstance(raw, bool):
        return raw, None if raw else "Verification returned False", {}
    if isinstance(raw, Mapping):
        valid = bool(raw.get("valid", False))
        error = raw.get("error")
        return valid, str(error) if error is not None else None, dict(raw)
    valid = bool(getattr(raw, "valid", False))
    error = getattr(raw, "error", None)
    details: dict[str, Any] = {}
    for attr in ("agent_id", "domain", "key_id", "status"):
        val = getattr(raw, attr, None)
        if val is not None:
            details[attr] = val
    return valid, str(error) if error is not None else None, details


class CreduentAgentMiddleware:
    """Middleware factory for Creduent cryptographic agent identity verification.

    Args:
        agent_uri: Default ``creduent://`` or ``agent://`` URI to verify when
            the turn event or tool arguments do not supply one explicitly.
        timeout: Network/DNS resolution timeout in seconds.
        mode: ``VerificationMode.ENFORCE`` (block unverified turns/tools) or
            ``VerificationMode.ADVISORY`` (record warning and allow through).
        require_uri: If True, missing ``agent_uri`` is treated as a failure.
        cache_ttl_seconds: Seconds to cache successful verification results.
            Set to ``0`` to disable caching.
        verify_fn: Optional custom verifier ``(agent_uri, timeout) -> result``
            for testing or custom resolvers.
        on_decision: Optional callback invoked with each ``CreduentDecision``.
    """

    def __init__(
        self,
        agent_uri: str | None = None,
        *,
        timeout: float = 10.0,
        mode: VerificationMode = VerificationMode.ENFORCE,
        require_uri: bool = True,
        cache_ttl_seconds: float = 300.0,
        verify_fn: Callable[[str, float], Any] | None = None,
        on_decision: Callable[[CreduentDecision], None] | None = None,
    ) -> None:
        self.agent_uri = agent_uri
        self.timeout = timeout
        self.mode = mode
        self.require_uri = require_uri
        self.cache_ttl_seconds = cache_ttl_seconds
        self._verify_fn = verify_fn or _default_verify
        self.on_decision = on_decision
        self._decisions: list[CreduentDecision] = []
        self._cache: dict[str, tuple[float, bool, str | None, dict[str, Any]]] = {}

    def __call__(self, event: "BaseEvent", context: "Context") -> "BaseMiddleware":
        """Create a per-turn middleware instance sharing this factory's state."""
        return _CreduentPerTurn(event, context, self)

    @property
    def decisions(self) -> list[CreduentDecision]:
        """Return a copy of recorded verification decisions."""
        return list(self._decisions)

    def reset(self) -> None:
        """Clear recorded decisions and cached verification results."""
        self._decisions.clear()
        self._cache.clear()

    def clear_cache(self) -> None:
        """Clear only the verification TTL cache."""
        self._cache.clear()

    async def _verify_uri(self, uri: str) -> tuple[bool, str | None, dict[str, Any], bool]:
        """Verify ``uri`` using the TTL cache and configured verifier."""
        now = time.monotonic()
        if self.cache_ttl_seconds > 0 and uri in self._cache:
            expires_at, valid, error, details = self._cache[uri]
            if now < expires_at:
                return valid, error, dict(details), True
            del self._cache[uri]

        try:
            raw = await asyncio.to_thread(self._verify_fn, uri, self.timeout)
            valid, error, details = _normalize_result(raw)
        except Exception as exc:
            return False, str(exc), {}, False

        if valid and self.cache_ttl_seconds > 0:
            self._cache[uri] = (now + self.cache_ttl_seconds, valid, error, dict(details))

        return valid, error, details, False


class _CreduentPerTurn(BaseMiddleware):
    """Per-turn middleware instance that verifies Creduent agent identities."""

    def __init__(
        self,
        event: "BaseEvent",
        context: "Context",
        factory: CreduentAgentMiddleware,
    ) -> None:
        super().__init__(event, context)
        self._factory = factory
        self._agent_name = self._get_agent_name(context) or "unknown"

    async def on_turn(
        self,
        call_next: "AgentTurn",
        event: "BaseEvent",
        context: "Context",
    ) -> ModelResponse:
        """Verify the configured or event-supplied agent URI before the turn runs."""
        uri = self._extract_uri_from_event(event) or self._factory.agent_uri
        decision = await self._evaluate(uri, tool_name="*")

        if self._factory.mode == VerificationMode.ENFORCE and decision.action == "DENY":
            target = uri or "<missing>"
            return ModelResponse(
                message=ModelMessage(content=f"[CREDUENT DENIED] Verification failed for '{target}': {decision.error}")
            )

        return await call_next(event, context)

    async def on_tool_execution(
        self,
        call_next: "ToolExecution",
        event: "ToolCallEvent",
        context: "Context",
    ) -> "ToolResultType":
        """Verify the target agent URI before executing a delegated tool call."""
        uri = self._extract_uri_from_tool_event(event) or self._factory.agent_uri
        decision = await self._evaluate(uri, tool_name=event.name)

        if self._factory.mode == VerificationMode.ENFORCE and decision.action == "DENY":
            target = uri or "<missing>"
            return ToolErrorEvent.from_call(
                event,
                error=ValueError(f"[CREDUENT DENIED] Tool '{event.name}' blocked for '{target}': {decision.error}"),
            )

        return await call_next(event, context)

    async def _evaluate(self, uri: str | None, *, tool_name: str) -> CreduentDecision:
        start = time.perf_counter()
        if not uri:
            if not self._factory.require_uri:
                decision = CreduentDecision(
                    valid=True,
                    action="ALLOW",
                    mode=self._factory.mode.value,
                    agent_name=self._agent_name,
                    tool_name=tool_name,
                    agent_uri=None,
                    evaluation_time_ms=round((time.perf_counter() - start) * 1000, 3),
                )
            else:
                action = "DENY" if self._factory.mode == VerificationMode.ENFORCE else "WARN"
                decision = CreduentDecision(
                    valid=False,
                    action=action,
                    mode=self._factory.mode.value,
                    agent_name=self._agent_name,
                    tool_name=tool_name,
                    agent_uri=None,
                    error="No agent_uri provided for verification",
                    evaluation_time_ms=round((time.perf_counter() - start) * 1000, 3),
                )
        else:
            valid, error, details, cached = await self._factory._verify_uri(uri)
            if valid:
                action = "ALLOW"
            elif self._factory.mode == VerificationMode.ENFORCE:
                action = "DENY"
            else:
                action = "WARN"
            decision = CreduentDecision(
                valid=valid,
                action=action,
                mode=self._factory.mode.value,
                agent_name=self._agent_name,
                tool_name=tool_name,
                agent_uri=uri,
                error=error,
                evaluation_time_ms=round((time.perf_counter() - start) * 1000, 3),
                cached=cached,
                details=details,
            )

        self._factory._decisions.append(decision)
        if self._factory.on_decision is not None:
            self._factory.on_decision(decision)
        return decision

    @staticmethod
    def _extract_uri_from_event(event: "BaseEvent") -> str | None:
        direct = getattr(event, "agent_uri", None)
        if isinstance(direct, str) and direct:
            return direct
        metadata = getattr(event, "metadata", None)
        if isinstance(metadata, Mapping):
            meta_uri = metadata.get("agent_uri")
            if isinstance(meta_uri, str) and meta_uri:
                return meta_uri
        return None

    @staticmethod
    def _extract_uri_from_tool_event(event: "ToolCallEvent") -> str | None:
        args = getattr(event, "serialized_arguments", None)
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                return None
        if isinstance(args, Mapping):
            arg_uri = args.get("agent_uri")
            if isinstance(arg_uri, str) and arg_uri:
                return arg_uri
        return None

    @staticmethod
    def _get_agent_name(context: "Context") -> str | None:
        deps = getattr(context, "dependencies", None)
        if not isinstance(deps, Mapping):
            return None
        agent = deps.get(AGENT_CONTEXT_DEPENDENCY_KEY)
        name = getattr(agent, "name", None)
        return str(name) if name is not None else None
