# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for Creduent cryptographic agent identity verification middleware."""

import json
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from ag2.events import ModelMessage, ModelResponse, ToolCallEvent, ToolErrorEvent
from ag2.middleware import BaseMiddleware
from ag2.utils import AGENT_CONTEXT_DEPENDENCY_KEY

from ag2_extensions.creduent import (
    CreduentAgentMiddleware,
    CreduentDecision,
    VerificationMode,
)
from ag2_extensions.creduent.middleware import _CreduentPerTurn


@dataclass
class _FakeResult:
    valid: bool
    error: str | None = None
    domain: str | None = None


def _make_context(agent_name: str = "assistant") -> MagicMock:
    ctx = MagicMock()
    agent = MagicMock()
    agent.name = agent_name
    ctx.dependencies = {AGENT_CONTEXT_DEPENDENCY_KEY: agent}
    return ctx


def _make_tool_event(name: str = "delegate", arguments: dict[str, Any] | None = None) -> MagicMock:
    event = MagicMock(spec=ToolCallEvent)
    event.name = name
    args = arguments or {}
    event.serialized_arguments = args
    event.arguments = json.dumps(args)
    event.call_id = "call-1"
    return event


class TestFactoryAndCache:
    def test_call_returns_base_middleware(self):
        mw = CreduentAgentMiddleware(agent_uri="creduent://assistant.dev/agent")
        ctx = _make_context()
        per_turn = mw(MagicMock(), ctx)

        assert isinstance(per_turn, BaseMiddleware)
        assert isinstance(per_turn, _CreduentPerTurn)

    @pytest.mark.asyncio
    async def test_ttl_cache_reuses_valid_result(self):
        calls = 0

        def verify_fn(uri: str, timeout: float) -> _FakeResult:
            nonlocal calls
            calls += 1
            return _FakeResult(valid=True, domain="assistant.dev")

        mw = CreduentAgentMiddleware(
            agent_uri="creduent://assistant.dev/agent",
            cache_ttl_seconds=60.0,
            verify_fn=verify_fn,
        )
        ctx = _make_context()
        call_next = AsyncMock(return_value=ModelResponse(message=ModelMessage(content="ok")))

        await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)
        await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)

        assert calls == 1
        assert len(mw.decisions) == 2
        assert mw.decisions[0].cached is False
        assert mw.decisions[1].cached is True

        mw.reset()
        assert mw.decisions == []


class TestOnTurnVerification:
    @pytest.mark.asyncio
    async def test_valid_uri_allows_turn(self):
        recorded: list[CreduentDecision] = []
        mw = CreduentAgentMiddleware(
            agent_uri="creduent://assistant.dev/agent",
            verify_fn=lambda uri, timeout: _FakeResult(valid=True, domain="assistant.dev"),
            on_decision=recorded.append,
        )
        ctx = _make_context()
        expected = ModelResponse(message=ModelMessage(content="verified"))
        call_next = AsyncMock(return_value=expected)

        res = await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)

        assert res is expected
        call_next.assert_awaited_once()
        assert recorded[0].action == "ALLOW"
        assert recorded[0].valid is True

    @pytest.mark.asyncio
    async def test_invalid_uri_blocks_turn_in_enforce_mode(self):
        mw = CreduentAgentMiddleware(
            agent_uri="creduent://untrusted.example/agent",
            mode=VerificationMode.ENFORCE,
            verify_fn=lambda uri, timeout: _FakeResult(valid=False, error="DNSSEC mismatch"),
        )
        ctx = _make_context()
        call_next = AsyncMock()

        res = await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)

        call_next.assert_not_awaited()
        assert isinstance(res, ModelResponse)
        assert res.message is not None
        assert "[CREDUENT DENIED]" in str(res.message.content)
        assert mw.decisions[0].action == "DENY"

    @pytest.mark.asyncio
    async def test_invalid_uri_warns_and_continues_in_advisory_mode(self):
        mw = CreduentAgentMiddleware(
            agent_uri="creduent://untrusted.example/agent",
            mode=VerificationMode.ADVISORY,
            verify_fn=lambda uri, timeout: {"valid": False, "error": "signature invalid"},
        )
        ctx = _make_context()
        expected = ModelResponse(message=ModelMessage(content="continued"))
        call_next = AsyncMock(return_value=expected)

        res = await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)

        assert res is expected
        call_next.assert_awaited_once()
        assert mw.decisions[0].action == "WARN"

    @pytest.mark.asyncio
    async def test_missing_uri_blocks_when_required(self):
        mw = CreduentAgentMiddleware(require_uri=True)
        ctx = _make_context()
        call_next = AsyncMock()

        res = await mw(MagicMock(), ctx).on_turn(call_next, MagicMock(), ctx)

        call_next.assert_not_awaited()
        assert res.message is not None
        assert "[CREDUENT DENIED]" in str(res.message.content)
        assert mw.decisions[0].error == "No agent_uri provided for verification"


class TestOnToolExecution:
    @pytest.mark.asyncio
    async def test_tool_arg_uri_overrides_default_and_blocks_on_failure(self):
        seen_uris: list[str] = []

        def verify_fn(uri: str, timeout: float) -> bool:
            seen_uris.append(uri)
            return uri == "creduent://trusted.dev/agent"

        mw = CreduentAgentMiddleware(
            agent_uri="creduent://trusted.dev/agent",
            verify_fn=verify_fn,
        )
        ctx = _make_context()
        per_turn = mw(MagicMock(), ctx)
        event = _make_tool_event(
            name="call_subagent",
            arguments={"agent_uri": "creduent://rogue.dev/agent"},
        )
        call_next = AsyncMock()

        res = await per_turn.on_tool_execution(call_next, event, ctx)

        assert seen_uris == ["creduent://rogue.dev/agent"]
        call_next.assert_not_awaited()
        assert isinstance(res, ToolErrorEvent)
        assert mw.decisions[0].tool_name == "call_subagent"

    @pytest.mark.asyncio
    async def test_tool_json_string_args_extracts_agent_uri(self):
        seen_uris: list[str] = []

        def verify_fn(uri: str, timeout: float) -> bool:
            seen_uris.append(uri)
            return uri == "creduent://trusted.dev/agent"

        mw = CreduentAgentMiddleware(
            agent_uri="creduent://trusted.dev/agent",
            verify_fn=verify_fn,
        )
        ctx = _make_context()
        per_turn = mw(MagicMock(), ctx)
        event = _make_tool_event(name="call_subagent")
        event.serialized_arguments = json.dumps({"agent_uri": "creduent://rogue.dev/agent"})
        call_next = AsyncMock()

        res = await per_turn.on_tool_execution(call_next, event, ctx)

        assert seen_uris == ["creduent://rogue.dev/agent"]
        call_next.assert_not_awaited()
        assert isinstance(res, ToolErrorEvent)

    @pytest.mark.asyncio
    async def test_verifier_exception_is_caught_and_denied(self):
        def failing_verify(uri: str, timeout: float) -> None:
            raise RuntimeError("DNS timeout")

        mw = CreduentAgentMiddleware(
            agent_uri="creduent://assistant.dev/agent",
            verify_fn=failing_verify,
        )
        ctx = _make_context()
        per_turn = mw(MagicMock(), ctx)
        event = _make_tool_event(name="delegate")
        call_next = AsyncMock()

        res = await per_turn.on_tool_execution(call_next, event, ctx)

        call_next.assert_not_awaited()
        assert isinstance(res, ToolErrorEvent)
        assert mw.decisions[0].error == "DNS timeout"
