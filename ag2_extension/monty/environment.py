# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import ExitStack, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from os import PathLike, fspath
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol, Self, TypedDict

from ag2.annotations import Variable
from ag2.context import ConversationContext
from ag2.tools.code import CodeLanguage, CodeRunResult
from ag2.tools.sandbox import HostCallback
from ag2.tools.types import FunctionDefinition
from pydantic import JsonValue
from pydantic_monty import (
    AsyncMonty,
    AsyncMontySession,
    CollectString,
    ExternalModule,
    MontyError,
    MountDir,
    OSPolicy,
    OsHandler,
    PrintCallback,
    ResourceLimits,
    TypeCheckFormat,
)

from .callbacks import dump_state, run_with_tools


@dataclass(frozen=True, slots=True, kw_only=True)
class MontyMount:
    """Declare a directory to open for each Monty session, without opening it now.

    ``overlay`` discards writes after each run. ``read-write`` modifies host files.
    Omit ``memory_usage_limit`` to use Monty's default per-mount budget.
    """

    host_path: str | PathLike[str]
    virtual_path: str | PathLike[str]
    mode: Literal["read-only", "read-write", "overlay"] = "overlay"
    write_bytes_limit: int | None = None
    memory_usage_limit: int | None = None

    def _open(self) -> MountDir:
        return MountDir(
            host_path=Path(self.host_path),
            virtual_path=fspath(self.virtual_path),
            mode=self.mode,
            write_bytes_limit=self.write_bytes_limit,
            **({"memory_usage_limit": self.memory_usage_limit} if self.memory_usage_limit is not None else {}),
        )


def _check_size(value: Any, remaining: int, depth: int = 0) -> int:
    # Count repeated references each time: a small shared list can expand into
    # a huge string. Stop before asking Python to render the entire container.
    if depth > 64 or remaining < 0:
        raise ValueError("Monty result is too large or deeply nested")
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        remaining -= 2
        for index, item in enumerate(value):
            if index:
                remaining -= 2  # ", " between items
            remaining = _check_size(item, remaining, depth + 1)
            if isinstance(value, dict):
                remaining = _check_size(value[item], remaining - 2, depth + 1)  # ": "
    else:
        if isinstance(value, (str, bytes, bytearray)) and len(value) > remaining:
            raise ValueError("Monty result is too large")
        remaining -= len(repr(value) if depth else str(value))
    if remaining < 0:
        raise ValueError("Monty result is too large")
    return remaining


class _CheckoutOptions(TypedDict):
    os_policy: OSPolicy | None
    script_name: str
    type_check: bool
    type_check_stubs: str | None
    type_check_format: TypeCheckFormat | None
    type_check_color: bool
    assert_message_annotations: bool | int
    print_flush_interval: float | None


# AG2 1.4.4 has no turn state. Avoid importing a private class from newer AG2.
class _TurnState(Protocol):
    resources: dict[object, Any] | None


def _require_active_turn(state: _TurnState | None) -> dict[object, Any]:
    if state is None or state.resources is None:
        raise ValueError("Monty scope='turn' requires an active agent turn")
    return state.resources


# Host callbacks and their child tasks cannot wait for the lock their caller holds.
_callback_locks: ContextVar[tuple[asyncio.Lock, ...]] = ContextVar("monty_callback_locks", default=())


@dataclass(slots=True)
class _TurnSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    snapshot: bytes | None = field(default=None, repr=False)
    callback_state: bytes = field(default=b"{}", repr=False)


@dataclass(slots=True, kw_only=True)
class _MontySandbox:
    _result_limit: ClassVar[int] = 100_000

    environment: "MontyEnvironment"
    turn_state: _TurnState | None
    mounts: list[MontyMount]
    cwd: str | None
    os: OsHandler | None
    inputs: dict[str, Any] | None
    limits: ResourceLimits | None
    checkout: _CheckoutOptions
    skip_type_check: bool
    _open: bool = field(default=False, init=False)

    async def __aenter__(self) -> Self:
        self._open = True
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        self._open = False

    def _turn_session(self) -> _TurnSession:
        resources = _require_active_turn(self.turn_state)
        key = self.environment._turn_key
        if key not in resources:
            resources[key] = _TurnSession()
        session: _TurnSession = resources[key]
        return session

    async def _restore_turn(self, session: AsyncMontySession) -> None:
        # Look up the snapshot only after checkout, and check again before running user code.
        previous = self._turn_session().snapshot
        if previous is not None:
            await session.load_session(previous)
            _require_active_turn(self.turn_state)

    def _execution_limits(self, timeout: float | None) -> ResourceLimits:
        limits: ResourceLimits = {
            "max_feed_duration_secs": 30,
            "max_memory": 128 * 1024**2,
            "max_total_sleep_secs": 30,
        }
        if self.limits is not None:
            limits.update(self.limits)
        duration = limits["max_feed_duration_secs"]
        if timeout is not None and (duration is None or timeout < duration):
            limits["max_feed_duration_secs"] = timeout

        return limits

    def _result(self, printed: str, value: Any, exit_code: int) -> CodeRunResult:
        remaining = self._result_limit - len(printed)
        try:
            if value is not None:
                _check_size(value, remaining)
            rendered = "" if value is None else str(value)
            if len(rendered) > remaining:
                raise ValueError("Monty result is too large")
        except (ValueError, RecursionError, OverflowError) as exc:
            return CodeRunResult(str(exc)[: self._result_limit], 1)
        return CodeRunResult(printed + rendered, exit_code)

    async def run_code(self, code: str, language: CodeLanguage, *, timeout: float | None = None) -> CodeRunResult:
        if not self._open:
            raise RuntimeError("Monty sandbox is not open")
        if language != "python":
            return CodeRunResult("Monty only supports Python", 2)

        return await self._run(code, inputs=self.inputs, timeout=timeout)

    async def run_code_with_callbacks(
        self, code: str, *, functions: Sequence[FunctionDefinition], callback: HostCallback
    ) -> CodeRunResult:
        """Run one fresh Python program with awaited methods on ``tools``."""
        if not self._open:
            raise RuntimeError("Monty sandbox is not open")
        # Snapshot the bindings before waiting for a worker. The caller may reuse the input dict.
        inputs = self.inputs.copy() if self.inputs is not None else {}
        if "tools" in inputs:
            raise ValueError("Monty reserves the 'tools' input for callbacks")
        if self.turn_state is not None and "state" in inputs:
            raise ValueError("Monty reserves the 'state' input for turn-scoped callbacks")

        async def dispatch(name: str, arguments: dict[str, JsonValue]) -> JsonValue:
            if self.turn_state is None:
                return await callback(name, arguments)
            token = _callback_locks.set((*_callback_locks.get(), self._turn_session().lock))
            try:
                return await callback(name, arguments)
            finally:
                _callback_locks.reset(token)

        return await self._run(code, inputs=inputs, names=tuple(f.name for f in functions), callback=dispatch)

    async def _run(
        self,
        code: str,
        *,
        inputs: dict[str, Any] | None,
        timeout: float | None = None,
        names: Sequence[str] = (),
        callback: HostCallback | None = None,
    ) -> CodeRunResult:
        # Monty caps bytes; the combined result budget counts Unicode characters.
        output = CollectString(max_bytes=4 * self._result_limit)
        execute = partial(self._execute, code, inputs, timeout, output)

        try:
            # Keep only the lock while queued: the turn can end during either wait.
            lock = self._turn_session().lock if self.turn_state is not None else nullcontext()
            if lock in _callback_locks.get():
                raise RuntimeError("A Monty callback cannot re-enter the same environment in this turn")
            async with asyncio.timeout(timeout), lock:
                if self.turn_state is not None:
                    _require_active_turn(self.turn_state)
                if callback is None:
                    result, snapshot = await execute()
                else:
                    result, snapshot = await run_with_tools(names, callback, execute)
                # Publish only after checkout and pending callback cleanup, with no further await.
                if self.turn_state is None:
                    return result
                turn = self._turn_session()
                if snapshot is not None:
                    if callback is None:
                        turn.snapshot = snapshot
                    else:
                        turn.callback_state = snapshot
                return result
        except TimeoutError as exc:
            detail = str(exc) or f"execution exceeded {timeout}s"
            return self._result(output.output, f"TimeoutError: {detail}", 1)
        except MontyError as exc:
            return self._result(output.output, str(exc), 1)

    async def _execute(
        self,
        code: str,
        inputs: dict[str, Any] | None,
        timeout: float | None,
        output: CollectString,
        tools: ExternalModule | None = None,
        finish: Callable[[], bool] | None = None,
    ) -> tuple[CodeRunResult, bytes | None]:
        callback = self.environment.print_callback if tools is None else None
        pool = await self.environment._get_pool()
        async with pool.checkout(
            limits=self._execution_limits(timeout),
            external_modules=self.environment.external_modules if tools is None else {"tools": tools},
            **self.checkout,
        ) as session:
            if self.turn_state is not None and tools is None:
                await self._restore_turn(session)
            with ExitStack() as stack:
                mounts = [stack.enter_context(spec._open()) for spec in self.mounts] or None
                if tools is not None:
                    # Import separately to preserve line numbers. Monty picks the default cwd on the first feed.
                    # Declare state for the type checker, which cannot infer names from inputs.
                    prelude = "import tools" if self.turn_state is None else "import tools\nstate: dict"
                    await session.feed_run(prelude, mount=mounts, skip_type_check=self.skip_type_check)
                    if self.turn_state is not None:
                        await session.feed_run(
                            "import json as _json\nstate = _json.loads(state)",
                            inputs={"state": self._turn_session().callback_state},
                            skip_type_check=True,
                        )
                        _require_active_turn(self.turn_state)
                value = await session.feed_run(
                    code,
                    print_callback=output if callback is None else callback,
                    skip_type_check=self.skip_type_check,
                    mount=mounts,
                    cwd=self.cwd,
                    os=self.os,
                    inputs=inputs,
                    external_lookup=self.environment.external_lookup if tools is None else None,
                )
            # AG2 may mask nested cleanup failures when cancelling a callback.
            if self.turn_state is not None and finish is not None and not finish():
                return CodeRunResult("Await all tool calls before saving state. State unchanged.", 1), None
            result = self._result(output.output, value, 0)
            if self.turn_state is None or result.exit_code:
                return result, None
            turn = self._turn_session()
            snapshot = await session.dump() if tools is None else await dump_state(session, turn.callback_state)
            if snapshot is None:
                return CodeRunResult("Monty 'state' must round-trip through JSON. State unchanged.", 1), None
            if len(snapshot) > self.environment.max_snapshot_bytes:
                return CodeRunResult("Monty snapshot too large. State unchanged; retain less data.", 1), None
            return result, snapshot


@dataclass(slots=True, kw_only=True)
class MontyEnvironment:
    """Run Monty's Python subset with no filesystem access by default.

    ``scope="call"`` starts fresh for each snippet. ``scope="turn"`` keeps
    Python state across successful calls in one agent turn, up to
    ``max_snapshot_bytes`` of serialized state, without reserving a worker.
    Turn scope requires AG2 with turn state support (not in AG2 1.4.4).

    ``run_code_with_callbacks`` always starts a fresh session with the supplied
    ``tools``, omits external lookups and modules, and captures prints in the
    result. In turn scope only the JSON-compatible ``state`` dictionary carries
    over between callback programs. It starts empty and stays separate from
    ordinary Python snapshots. Await every tool call before returning. A host
    callback cannot re-enter this environment in the same turn. The caller
    owns the outer timeout.

    Pass one ``MontyMount`` or a list of them as ``mount``.
    Each session opens its own directories and closes them on exit.
    Calls on the same event loop share a lazily started worker pool. After
    the last call, await ``aclose()`` or exit the environment's async context.

    Pool, checkout and feed options follow pydantic-monty. Host functions in
    ``external_modules`` and ``external_lookup`` run outside AG2 tool middleware.
    A custom ``print_callback`` receives printed text instead of the model.
    Synchronous host callbacks block the event loop and cannot be interrupted
    by the adapter timeout. Worker startup and mount setup failures propagate
    to the caller rather than returning host paths in the model's output.
    """

    scope: Literal["call", "turn"] = "call"
    max_snapshot_bytes: int = 8 * 1024**2
    _turn_key: object = field(default_factory=object, init=False, repr=False, compare=False)

    # AsyncMonty: fixed for the lifetime of the pool.
    binary_path: str | PathLike[str] | None = None
    min_processes: int = 1
    max_processes: int | None = None
    checkout_timeout: float | None = None
    request_timeout: float | None = None
    execution_clock: Literal["wall", "cpu"] = "wall"
    max_checkouts_per_worker: int | None = 1000
    feed_duration_limit_grace: float | None = 1.0
    turn_duration_limit_grace: float | None = 1.0
    stream_async_calls: bool = False
    pre_warm: int = 0

    # AsyncMonty.checkout
    script_name: str | Variable = "main.py"
    limits: ResourceLimits | Variable | None = None
    type_check: bool | Variable = False
    type_check_stubs: str | Variable | None = None
    type_check_format: TypeCheckFormat | Variable | None = None
    type_check_color: bool | Variable = False
    assert_message_annotations: bool | int | Variable = True
    print_flush_interval: float | Variable | None = None
    os_policy: OSPolicy | Variable | None = None
    external_modules: Mapping[str, ExternalModule | Callable[[], Awaitable[ExternalModule]]] | None = None

    # AsyncMontySession.feed_run
    inputs: dict[str, Any] | Variable | None = None
    external_lookup: dict[str, Any] | None = None
    print_callback: PrintCallback | None = None
    mount: MontyMount | list[MontyMount] | None = None
    cwd: str | PathLike[str] | Variable | None = None
    os: OsHandler | None = None
    skip_type_check: bool | Variable = False

    _pool: AsyncMonty | None = field(default=None, init=False, repr=False, compare=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.scope not in ("call", "turn"):
            raise ValueError("Monty scope must be 'call' or 'turn'")
        if self.max_snapshot_bytes <= 0:
            raise ValueError("max_snapshot_bytes must be positive")

    async def _get_pool(self) -> AsyncMonty:
        async with self._lock:
            if self._pool is None:
                pool = AsyncMonty(
                    binary_path=Path(self.binary_path) if self.binary_path is not None else None,
                    min_processes=self.min_processes,
                    max_processes=self.max_processes,
                    checkout_timeout=self.checkout_timeout,
                    request_timeout=self.request_timeout,
                    execution_clock=self.execution_clock,
                    max_checkouts_per_worker=self.max_checkouts_per_worker,
                    feed_duration_limit_grace=self.feed_duration_limit_grace,
                    turn_duration_limit_grace=self.turn_duration_limit_grace,
                    stream_async_calls=self.stream_async_calls,
                    pre_warm=self.pre_warm,
                )
                self._pool = await pool.__aenter__()
            return self._pool

    async def aclose(self) -> None:
        """Stop the workers after all calls finish. A later call starts a new pool."""
        async with self._lock:
            if self._pool is not None:
                pool, self._pool = self._pool, None
                await pool.__aexit__(None, None, None)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        # Tool registration must not duplicate a live pool or its lock.
        return self

    @staticmethod
    def _resolve(value: Any, name: str, context: ConversationContext | None) -> Any:
        if not isinstance(value, Variable):
            return value
        if context is None:
            raise ValueError(f"Monty `{name}` requires a context to resolve its Variable")
        key = value.name or name
        if key in context.variables:
            return context.variables[key]
        if value.default is not Ellipsis:
            return value.default
        if callable(value.default_factory):
            return value.default_factory()
        raise KeyError(f"Context variable {key!r} not found and no default provided")

    @property
    def interpreter_languages(self) -> tuple[CodeLanguage, ...]:
        return ("python",)

    def open_interpreter(self, context: ConversationContext | None = None) -> _MontySandbox:
        """Resolve per-call options without starting a worker until code runs."""
        turn_state = None
        if self.scope == "turn":
            if context is not None and not hasattr(context, "_turn_state"):
                raise ValueError("Monty scope='turn' requires an AG2 version with turn state support. Upgrade AG2.")
            turn_state = getattr(context, "_turn_state", None)
            _require_active_turn(turn_state)
        cwd = self._resolve(self.cwd, "cwd", context)
        return _MontySandbox(
            environment=self,
            turn_state=turn_state,
            mounts=[self.mount] if isinstance(self.mount, MontyMount) else self.mount or [],
            os=self.os,
            cwd=fspath(cwd) if cwd is not None else None,
            inputs=self._resolve(self.inputs, "inputs", context),
            limits=self._resolve(self.limits, "limits", context),
            checkout=_CheckoutOptions(
                os_policy=self._resolve(self.os_policy, "os_policy", context),
                script_name=self._resolve(self.script_name, "script_name", context),
                type_check=self._resolve(self.type_check, "type_check", context),
                type_check_stubs=self._resolve(self.type_check_stubs, "type_check_stubs", context),
                type_check_format=self._resolve(self.type_check_format, "type_check_format", context),
                type_check_color=self._resolve(self.type_check_color, "type_check_color", context),
                assert_message_annotations=self._resolve(
                    self.assert_message_annotations, "assert_message_annotations", context
                ),
                print_flush_interval=self._resolve(self.print_flush_interval, "print_flush_interval", context),
            ),
            skip_type_check=self._resolve(self.skip_type_check, "skip_type_check", context),
        )
