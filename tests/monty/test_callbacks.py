# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
import gc
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
from ag2 import Context, MemoryStream, Variable
from ag2.context import ConversationContext
from ag2.tools.code import CodeRunResult
from ag2.tools.sandbox import CallbackSandbox
from ag2.tools.types import FunctionDefinition
from pydantic import JsonValue

from ag2_extension.monty import MontyEnvironment, MontyMount

monty = pytest.importorskip("pydantic_monty")
pytestmark = pytest.mark.asyncio

LOOKUP = (FunctionDefinition("lookup"),)


@pytest.mark.parametrize("type_check", [False, True])
async def test_public_callback_sandbox_passes_json_and_returns_prints_then_zero(type_check: bool) -> None:
    callback = AsyncMock(side_effect=[{"id": 7}, [{"amount": 0, "paid": True}, None]])
    context = Context(stream=MemoryStream())
    async with MontyEnvironment(type_check=type_check) as env, env.open_interpreter(context) as session:
        assert isinstance(session, CallbackSandbox)
        result = await session.run_code_with_callbacks(
            """
customer = await tools.lookup(email="user@example.org")
print("found", customer["id"])
orders = await tools.orders(customer=customer["id"], filters={"paid": [True, None]})
print(orders[1])
orders[0]["amount"]
""",
            functions=[*LOOKUP, FunctionDefinition("orders")],
            callback=callback,
        )
    assert result == CodeRunResult("found 7\nNone\n0", 0)
    assert callback.await_args_list == [
        call("lookup", {"email": "user@example.org"}),
        call("orders", {"customer": 7, "filters": {"paid": [True, None]}}),
    ]


async def test_print_only_and_callback_errors() -> None:
    callback = AsyncMock(side_effect=[ValueError("missing"), ValueError("failed")])
    output = monty.CollectString()
    async with MontyEnvironment(print_callback=output) as env, env.open_interpreter() as session:
        result = await session.run_code_with_callbacks(
            "try:\n    await tools.lookup()\nexcept ValueError as exc:\n    print(exc)",
            functions=LOOKUP,
            callback=callback,
        )
        assert result == CodeRunResult("missing\n", 0)
        assert output.output == ""
        failure = await session.run_code_with_callbacks(
            "print('start')\nawait tools.lookup()", functions=LOOKUP, callback=callback
        )
        assert failure == CodeRunResult("start\nValueError: failed", 1)


async def test_only_declared_methods_can_reach_the_host() -> None:
    other = Mock(return_value=123)
    module = monty.ExternalModule({"lookup": other, "hidden": other})
    callback = AsyncMock(return_value=42)
    async with (
        MontyEnvironment(
            external_lookup={"tools": other, "hidden": other},
            external_modules={"tools": module, "extra": module},
        ) as env,
        env.open_interpreter() as session,
    ):
        for code, error in [
            ("await tools.hidden()", "AttributeError"),
            ("hidden()", "NameError"),
            ("import extra\nextra.hidden()", "ModuleNotFoundError"),
            ("await tools.lookup(1)", "TypeError"),
            ("await tools.lookup(data=b'bytes')", "TypeError"),
        ]:
            result = await session.run_code_with_callbacks(code, functions=LOOKUP, callback=callback)
            assert result.exit_code == 1 and error in result.output
        callback.assert_not_awaited()
        result = await session.run_code_with_callbacks("await tools.lookup()", functions=LOOKUP, callback=callback)
        assert result == CodeRunResult("42", 0)
        callback.assert_awaited_once_with("lookup", {})
        other.assert_not_called()
        assert await session.run_code("import tools\ntools.lookup() + hidden()", "python") == CodeRunResult("246", 0)


@pytest.mark.parametrize(("cwd", "expected"), [(None, "work"), ("/other", "other")])
async def test_callback_relative_paths_use_first_mount_or_explicit_cwd(
    tmp_path: Path, cwd: str | None, expected: str
) -> None:
    mounts = []
    for name in ("work", "other"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "report.txt").write_text(name)
        mounts.append(MontyMount(host_path=directory, virtual_path=f"/{name}"))

    async with MontyEnvironment(mount=mounts, cwd=cwd) as env, env.open_interpreter() as session:
        result = await session.run_code_with_callbacks(
            "path = await tools.lookup()\nopen(path).read()",
            functions=LOOKUP,
            callback=AsyncMock(return_value="report.txt"),
        )
        assert result == CodeRunResult(expected, 0)


async def test_reserved_input_is_rejected_only_for_callbacks() -> None:
    async with (
        MontyEnvironment(inputs=Variable(default_factory=lambda: {"tools": 42})) as env,
        env.open_interpreter(Context(stream=MemoryStream())) as session,
    ):
        with pytest.raises(ValueError, match="tools"):
            await session.run_code_with_callbacks("await tools.lookup()", functions=LOOKUP, callback=AsyncMock())
        assert await session.run_code("tools", "python") == CodeRunResult("42", 0)


async def test_input_changes_while_queued_cannot_replace_tools() -> None:
    inputs = {"value": 40}
    queued = asyncio.Event()
    async with MontyEnvironment(inputs=inputs) as env, env.open_interpreter() as session:

        async def run() -> CodeRunResult:
            queued.set()
            return await session.run_code_with_callbacks(
                "value + await tools.lookup()", functions=LOOKUP, callback=AsyncMock(return_value=2)
            )

        task = asyncio.create_task(run())
        await queued.wait()
        inputs["tools"] = 0
        assert await task == CodeRunResult("42", 0)


@pytest.mark.parametrize("name", ["_private", "class", "not.valid", "lookup", "\u212a"])
async def test_invalid_or_duplicate_methods_fail_before_dispatch(name: str) -> None:
    callback = AsyncMock()
    async with MontyEnvironment() as env, env.open_interpreter() as session:
        with pytest.raises(ValueError, match="tool name"):
            await session.run_code_with_callbacks(
                "await tools.lookup()", functions=[*LOOKUP, FunctionDefinition(name)], callback=callback
            )
    callback.assert_not_awaited()


def _turn() -> ConversationContext:
    # AG2 1.4.4 has the callback protocol but cannot create a turn.
    return Mock(spec=ConversationContext, _turn_state=SimpleNamespace(resources={}))


async def test_state_input_is_reserved_only_for_turn_callbacks() -> None:
    async with MontyEnvironment(scope="turn", inputs={"state": 42}) as env, env.open_interpreter(_turn()) as session:
        with pytest.raises(ValueError, match="state"):
            await session.run_code_with_callbacks("state", functions=[], callback=AsyncMock())
        assert await session.run_code("state", "python") == CodeRunResult("42", 0)

    async with MontyEnvironment(inputs={"state": 42}) as env, env.open_interpreter() as session:
        assert await session.run_code_with_callbacks("state", functions=[], callback=AsyncMock()) == CodeRunResult(
            "42", 0
        )


@pytest.mark.parametrize("type_check", [False, True])
async def test_callback_state_is_separate_from_python_snapshots_and_other_turns(type_check: bool) -> None:
    first, second = _turn(), _turn()
    rows = [{"id": 7, "tags": [None, False, "猫"]}]
    search = AsyncMock(return_value=rows)
    read = AsyncMock(return_value=42)
    async with MontyEnvironment(scope="turn", max_processes=1, type_check=type_check) as env:
        async with env.open_interpreter(first) as session:
            assert await session.run_code("state = 40", "python") == CodeRunResult("", 0)
            result = await session.run_code_with_callbacks(
                "assert state == {}\nstate['results'] = await tools.lookup()", functions=LOOKUP, callback=search
            )
            assert result == CodeRunResult("", 0)
            assert await session.run_code("state + 2", "python") == CodeRunResult("42", 0)
        async with env.open_interpreter(second) as session:
            result = await session.run_code_with_callbacks("state", functions=[], callback=read)
            assert result == CodeRunResult("{}", 0)
        async with env.open_interpreter(first) as session:
            result = await session.run_code_with_callbacks(
                "await tools.read_sources(rows=state['results'])",
                functions=[FunctionDefinition("read_sources")],
                callback=read,
            )
            assert result == CodeRunResult("42", 0)
    search.assert_awaited_once_with("lookup", {})
    read.assert_awaited_once_with("read_sources", {"rows": rows})


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "revoked"])
async def test_callback_aliases_cannot_reach_a_later_catalog(replaced: bool) -> None:
    previous = AsyncMock(return_value=41)
    current = AsyncMock(return_value=42)
    async with MontyEnvironment(scope="turn", max_processes=1) as env, env.open_interpreter(_turn()) as session:
        run = session.run_code_with_callbacks
        setup = """
state["value"] = await tools.lookup()
method = tools.lookup
module = tools
nested = [{"item": [tools.lookup]}]
def capture(fn):
    return lambda: fn()
closure = capture(tools.lookup)
late = lambda: tools.lookup()
async def deferred():
    return await tools.lookup()
pending = deferred()
tools = "shadowed"
"""
        assert await run(setup, functions=LOOKUP, callback=previous) == CodeRunResult("", 0)
        catalog = LOOKUP if replaced else ()
        # Check all aliases on the very next program, before another checkout can clear them.
        result = await run(
            "sorted(k for k in locals() if not k.startswith('_')), state['value']", functions=catalog, callback=current
        )
        assert result == CodeRunResult("(['state', 'tools'], 41)", 0)
        previous.assert_awaited_once_with("lookup", {})
        current.assert_not_awaited()
        result = await run("await tools.lookup()", functions=catalog, callback=current)
        if replaced:
            assert result == CodeRunResult("42", 0)
            current.assert_awaited_once_with("lookup", {})
        else:
            assert result.exit_code == 1 and "AttributeError" in result.output
            current.assert_not_awaited()


async def test_failed_programs_leave_detached_data_unchanged() -> None:
    callback = AsyncMock(side_effect=ValueError("failed"))
    async with (
        MontyEnvironment(scope="turn", max_snapshot_bytes=32, max_processes=1) as env,
        env.open_interpreter(_turn()) as session,
    ):
        run = session.run_code_with_callbacks
        assert await run("state['data'] = [42]", functions=[], callback=callback) == CodeRunResult("", 0)
        for code, error in [
            ("1 / 0", "ZeroDivisionError"),
            ("await tools.lookup()", "failed"),
            ("'x' * 100001", "result is too large"),
            ("state['big'] = '猫' * 5", "snapshot too large"),
        ]:
            result = await run(f"state['data'].append(0)\n{code}", functions=LOOKUP, callback=callback)
            assert result.exit_code == 1 and error in result.output
        callback.assert_awaited_once_with("lookup", {})
        assert await run("state['data']", functions=[], callback=callback) == CodeRunResult("[42]", 0)


@pytest.mark.parametrize(
    "invalid",
    [
        "state = []",
        "state['bad'] = tools",
        "state['bad'] = tools.lookup",
        "state['bad'] = [{'alias': [tools.lookup]}]",
        "state['bad'] = lambda: tools.lookup()",
        "async def deferred(): return await tools.lookup()\nstate['bad'] = deferred()",
        "state['cycle'] = state",
        "state['bad'] = float('inf')",
        "state['bad'] = {1: 'non-string key'}",
        "state['bad'] = (1, 2)",
    ],
)
async def test_invalid_state_rejects_the_entire_update(invalid: str) -> None:
    callback = AsyncMock()
    async with MontyEnvironment(scope="turn", max_processes=1) as env, env.open_interpreter(_turn()) as session:
        run = session.run_code_with_callbacks
        assert await run("state['x'] = 42", functions=[], callback=callback) == CodeRunResult("", 0)
        result = await run(f"state['x'] = 0\n{invalid}", functions=LOOKUP, callback=callback)
        assert result.exit_code == 1
        assert await run("state", functions=[], callback=callback) == CodeRunResult("{'x': 42}", 0)
    callback.assert_not_awaited()


async def test_only_explicit_state_survives_and_inputs_are_reapplied() -> None:
    inputs = {"base": 40}
    async with (
        MontyEnvironment(scope="turn", inputs=inputs, max_snapshot_bytes=64) as env,
        env.open_interpreter(_turn()) as session,
    ):
        run = session.run_code_with_callbacks
        setup = """
x = base
state["tools"] = {"_private key": x}
base = 0
temporary = "a" * 1000
locals = tools.lookup
"""
        callback = AsyncMock()
        assert await run(setup, functions=LOOKUP, callback=callback) == CodeRunResult("", 0)
        callback.assert_not_awaited()
        inputs["base"] = 2
        code = "assert 'x' not in locals() and 'temporary' not in locals()\nstate['tools']['_private key'] + base"
        assert await run(code, functions=[], callback=callback) == CodeRunResult("42", 0)
        assert await run("state.clear()", functions=[], callback=callback) == CodeRunResult("", 0)
        assert await run("state", functions=[], callback=callback) == CodeRunResult("{}", 0)


@pytest.mark.parametrize("count", [1420, 1470, 2100])
async def test_expanded_state_can_be_read_or_update_is_rejected(count: int) -> None:
    async with (
        MontyEnvironment(scope="turn", limits={"max_memory": 1024**2}) as env,
        env.open_interpreter(_turn()) as session,
    ):
        run = session.run_code_with_callbacks
        callback = AsyncMock()
        assert await run("state['x'] = 42", functions=[], callback=callback) == CodeRunResult("", 0)
        # Repeated references expand into independent dictionaries on restore.
        result = await run(f"state['x'] = [{{'a': 1, 'b': 2}}] * {count}", functions=[], callback=callback)
        # Exact memory accounting depends on the worker build.
        if result.exit_code:
            assert "MemoryError" in result.output
            assert await run("state['x']", functions=[], callback=callback) == CodeRunResult("42", 0)
        else:
            assert await run("len(state['x'])", functions=[], callback=callback) == CodeRunResult(str(count), 0)


async def test_callback_cannot_wait_on_its_own_turn_lock() -> None:
    context = _turn()
    async with (
        asyncio.timeout(5),
        MontyEnvironment(scope="turn", max_processes=2) as env,
        env.open_interpreter(context) as session,
    ):

        async def nested(name: str, kwargs: dict[str, JsonValue]) -> int:
            async with env.open_interpreter(context) as inner:
                with pytest.raises(RuntimeError, match="re-enter"):
                    await inner.run_code("42", "python")
            return 42

        run = session.run_code_with_callbacks
        result = await run("state['x'] = await tools.lookup()", functions=LOOKUP, callback=nested)
        assert result.exit_code == 0
        assert await run("state['x']", functions=[], callback=nested) == CodeRunResult("42", 0)


async def test_turn_expiry_stops_further_dispatch() -> None:
    state = SimpleNamespace(resources={})
    context = Mock(spec=ConversationContext, _turn_state=state)
    callback = AsyncMock(side_effect=lambda *_: setattr(state, "resources", None))
    async with MontyEnvironment(scope="turn") as env, env.open_interpreter(context) as session:
        code = "await tools.lookup()\nawait tools.lookup()"
        result = await session.run_code_with_callbacks(code, functions=LOOKUP, callback=callback)
        assert result.exit_code == 1 and "active agent turn" in result.output
    callback.assert_awaited_once()


@pytest.mark.parametrize("reason", ["pending", "uncancel", "expired", "cancelled"])
async def test_updates_serialize_through_pending_callback_cleanup(reason: str) -> None:
    started, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    state = SimpleNamespace(resources={})
    context = Mock(spec=ConversationContext, _turn_state=state)

    async def callback(name: str, kwargs: dict[str, JsonValue]) -> None:
        if name == "ready":
            await started.wait()
            return
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()
            if reason == "uncancel":
                task = asyncio.current_task()
                assert task is not None
                task.uncancel()
                raise ValueError("cleanup failed")

    async with (
        asyncio.timeout(5),
        MontyEnvironment(scope="turn", max_processes=2) as env,
        env.open_interpreter(context) as session,
    ):
        run = session.run_code_with_callbacks
        assert await run("state['x'] = 42", functions=[], callback=callback) == CodeRunResult("", 0)
        # Check at guest exit. A callback can fail and leave the pending set during serialization.
        with patch("ag2_extension.monty.environment.dump_state", return_value=b"{}") as dump:
            task = asyncio.create_task(
                run(
                    "state['x'] = 0\npending = tools.wait()\nawait tools.ready()",
                    functions=[FunctionDefinition("wait"), FunctionDefinition("ready")],
                    callback=callback,
                )
            )
            await cleaning.wait()
            dump.assert_not_awaited()
        if reason == "expired":
            state.resources = None
            release.set()
            with pytest.raises(ValueError, match="active agent turn"):
                await task
            return
        async with asyncio.TaskGroup() as group:
            code = "state['x'] += 1\nstate['x']"
            increments = [group.create_task(run(code, functions=[], callback=callback)) for _ in range(2)]
            await asyncio.sleep(0)
            assert not any(step.done() for step in increments)
            if reason == "cancelled":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                release.set()
                assert (await task).exit_code == 1
        assert sorted(step.result().output for step in increments) == ["43", "44"]


async def test_one_worker_and_one_open_session_get_fresh_globals_and_bindings() -> None:
    first = AsyncMock(return_value="first")
    second = AsyncMock(return_value="second")
    async with MontyEnvironment(max_processes=1) as env, env.open_interpreter() as session:
        result = await session.run_code_with_callbacks(
            "private = await tools.lookup()\nprivate", functions=LOOKUP, callback=first
        )
        assert result == CodeRunResult("first", 0)
        for code, error in [("private", "NameError"), ("await tools.lookup()", "AttributeError")]:
            result = await session.run_code_with_callbacks(code, functions=[], callback=second)
            assert result.exit_code == 1 and error in result.output
        result = await session.run_code_with_callbacks("await tools.lookup()", functions=LOOKUP, callback=second)
        assert result == CodeRunResult("second", 0)
        assert "NameError" in (await session.run_code("tools", "python")).output
    with pytest.raises(RuntimeError, match="not open"):
        await session.run_code_with_callbacks("await tools.lookup()", functions=LOOKUP, callback=first)
    first.assert_awaited_once_with("lookup", {})
    second.assert_awaited_once_with("lookup", {})


async def test_concurrent_invocations_complete_in_reverse_order() -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(name: str, kwargs: dict[str, JsonValue]) -> str:
        entered.set()
        await release.wait()
        return "first"

    async with MontyEnvironment(max_processes=2) as env, env.open_interpreter() as session, asyncio.timeout(5):
        # Dispatch again after the other invocation has already closed its binding.
        code = "value = await tools.lookup()\nawait tools.lookup(previous=value)"
        async with asyncio.TaskGroup() as group:
            first = group.create_task(session.run_code_with_callbacks(code, functions=LOOKUP, callback=slow))
            await entered.wait()
            second = await session.run_code_with_callbacks(
                code, functions=LOOKUP, callback=AsyncMock(return_value="second")
            )
            assert second == CodeRunResult("second", 0)
            release.set()
        assert first.result() == CodeRunResult("first", 0)


@pytest.mark.parametrize("ending", ["42", "1 / 0"])
async def test_program_exit_settles_unawaited_calls(ending: str) -> None:
    started, settled = asyncio.Event(), asyncio.Event()

    async def callback(name: str, kwargs: dict[str, JsonValue]) -> None:
        if name == "ready":
            await started.wait()
            return
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            settled.set()

    async with MontyEnvironment() as env, env.open_interpreter() as session, asyncio.timeout(5):
        result = await session.run_code_with_callbacks(
            f"pending = tools.wait()\nawait tools.ready()\n{ending}",
            functions=[FunctionDefinition("wait"), FunctionDefinition("ready")],
            callback=callback,
        )
        assert settled.is_set()
        assert result.exit_code == (0 if ending == "42" else 1)


async def test_terminal_host_signal_bypasses_guest_exception_handlers() -> None:
    class FinalResult(BaseException):
        pass

    signal = FinalResult()
    callback = AsyncMock(side_effect=signal)
    async with MontyEnvironment() as env, env.open_interpreter() as session, asyncio.timeout(5):
        with pytest.raises(FinalResult) as caught:
            await session.run_code_with_callbacks(
                "try:\n    await tools.lookup()\nexcept BaseException:\n    await tools.lookup()",
                functions=LOOKUP,
                callback=callback,
            )
        assert caught.value is signal
        callback.assert_awaited_once_with("lookup", {})


async def test_terminal_traceback_does_not_retain_host_callback() -> None:
    class Host:
        async def __call__(self, name: str, kwargs: dict[str, JsonValue]) -> None:
            raise asyncio.CancelledError

    async with MontyEnvironment() as env, env.open_interpreter() as session:
        host = Host()
        reference = weakref.ref(host)
        with pytest.raises(asyncio.CancelledError):
            await session.run_code_with_callbacks("await tools.lookup()", functions=LOOKUP, callback=host)
        del host
        gc.collect()
        assert reference() is None


@pytest.mark.parametrize("turn", [False, True])
@pytest.mark.parametrize("reason", ["cancel", "timeout", "terminal"])
async def test_stop_settles_pending_calls_and_releases_capacity(reason: str, turn: bool) -> None:
    started, settled = asyncio.Event(), asyncio.Event()
    calls = []

    async def callback(name: str, kwargs: dict[str, JsonValue]) -> None:
        calls.append(name)
        if name == "wait":
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                settled.set()
        if name == "stop":
            await started.wait()
            raise asyncio.CancelledError("final result")

    expression = "await asyncio.gather(tools.wait(), tools.stop())" if reason == "terminal" else "await tools.wait()"
    code = f"import asyncio\ntry:\n    {expression}\nexcept BaseException:\n    pass\nawait tools.later()"
    functions = [FunctionDefinition(name) for name in ("wait", "stop", "later")]
    async with (
        MontyEnvironment(scope="turn" if turn else "call", max_processes=1) as env,
        env.open_interpreter(_turn()) as session,
        asyncio.timeout(5),
    ):
        if turn:
            await session.run_code_with_callbacks("state['data'] = [42]", functions=[], callback=callback)
            code = "state['data'].append(0)\n" + code

        async def run() -> CodeRunResult:
            return await session.run_code_with_callbacks(code, functions=functions, callback=callback)

        if reason == "timeout":
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(None) as deadline:
                    task = asyncio.create_task(run())
                    await started.wait()
                    deadline.reschedule(0)
                    await task
        elif reason == "cancel":
            task = asyncio.create_task(run())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(asyncio.CancelledError, match="final result"):
                await run()
        assert settled.is_set()
        assert "later" not in calls
        if turn:
            assert await session.run_code_with_callbacks(
                "state['data']", functions=[], callback=callback
            ) == CodeRunResult("[42]", 0)
        result = await session.run_code_with_callbacks(
            "await tools.lookup()", functions=LOOKUP, callback=AsyncMock(return_value=42)
        )
        assert result == CodeRunResult("42", 0)
