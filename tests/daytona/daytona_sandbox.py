# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
import os
from collections.abc import AsyncGenerator
from copy import deepcopy
from pathlib import PurePosixPath

import pytest
import pytest_asyncio

from tests.daytona import sdk_env

if not sdk_env().items() <= os.environ.items():
    raise RuntimeError("Run Daytona cases via test_daytona_sdk.py")
pytest.importorskip("daytona")

from ag2 import Variable
from ag2.tools.sandbox import ExecResult
from daytona import AsyncDaytona, DaytonaConfig, DaytonaError
from daytona.v2 import LimitExceededError, QueueTimeoutError, SandboxTerminalStateError
from dirty_equals import IsPartialDict

from ag2_extension.daytona.sandbox import DaytonaSandbox
from tests._gate import Gate
from tests.daytona._helpers import DaytonaApi
from tests.daytona._helpers import api as api


@pytest_asyncio.fixture
async def client(api: DaytonaApi) -> AsyncGenerator[AsyncDaytona]:
    client = AsyncDaytona(DaytonaConfig(api_key="test"))
    async with client:
        yield client


@pytest_asyncio.fixture
async def sandbox(client: AsyncDaytona) -> AsyncGenerator[DaytonaSandbox]:
    sandbox = DaytonaSandbox(client=client, params={}, workdir="/srv", timeout=17, create_timeout=1)
    try:
        yield sandbox
    finally:
        await sandbox.aclose()


class TestConstruction:
    @pytest.mark.parametrize("name", ["timeout", "create_timeout"])
    def test_invalid_seconds_rejected(self, client: AsyncDaytona, name: str) -> None:
        with pytest.raises(ValueError, match=f"`{name}`"):
            DaytonaSandbox(client=client, params={}, **{name: 0})  # type: ignore[arg-type]

    def test_variable_rejected(self, client: AsyncDaytona) -> None:
        with pytest.raises(TypeError, match="image must be a concrete value; got Variable"):
            DaytonaSandbox(client=client, params={}, image=Variable("image"))  # type: ignore[arg-type]

    def test_remote_workdir(self, sandbox: DaytonaSandbox) -> None:
        assert sandbox.workdir == PurePosixPath("/srv")
        assert sandbox.host_workdir is None


@pytest.mark.asyncio
class TestExec:
    async def test_empty_argv_fails_without_creating_a_sandbox(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        assert await sandbox.exec([]) == ExecResult(output="", exit_code=2)
        assert api.creates == api.commands == []

    async def test_quotes_argv_and_preserves_output_and_status(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.output = "42"
        assert await sandbox.exec(["python", "-c", "print(40+2)"]) == ExecResult(output="42", exit_code=0)

        api.output, api.outcome["exitCode"] = "starting\nmissing input", 7
        assert await sandbox.exec(["run", "an input; $x"], env={"MODE": "a b"}, timeout=0.5) == ExecResult(
            output="starting\nmissing input", exit_code=7
        )
        first, second = api.commands
        assert first == IsPartialDict({"shellCommand": "python -c 'print(40+2)'", "timeoutMs": 17000})
        assert "env" not in first
        assert second == IsPartialDict({
            "shellCommand": "run 'an input; $x'",
            "env": {"MODE": "a b"},
            "timeoutMs": 500,
        })

    @pytest.mark.parametrize(
        ("reason", "output", "expected"),
        [
            ("timed_out", "partial\n", ExecResult("partial\nExecution timed out after 17s", 124)),
            ("timed_out", "", ExecResult("Execution timed out after 17s", 124)),
            ("lost", "partial\n", ExecResult("partial\nDaytona error: command lost", 1)),
        ],
    )
    async def test_command_without_exit_code_fails(
        self, sandbox: DaytonaSandbox, api: DaytonaApi, reason: str, output: str, expected: ExecResult
    ) -> None:
        api.output, api.outcome = output, {"reason": reason}
        assert await sandbox.exec(["slow"]) == expected

    @pytest.mark.parametrize(
        ("status", "prefix", "exit_code"),
        [(408, "Execution timed out", 124), (429, "Daytona rate limit exceeded", 1), (403, "Daytona error", 1)],
    )
    async def test_sdk_errors_become_failed_results(
        self, sandbox: DaytonaSandbox, api: DaytonaApi, status: int, prefix: str, exit_code: int
    ) -> None:
        api.exec_status = status
        assert await sandbox.exec(["ls"]) == ExecResult(output=f"{prefix}: command failed", exit_code=exit_code)
        assert len(api.commands) == 1
        assert not sandbox.closed

    async def test_unknown_state_keeps_the_sandbox(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.exec_status, api.read_status = 403, 500
        assert await sandbox.exec(["ls"]) == ExecResult(output="Daytona error: command failed", exit_code=1)
        assert not sandbox.closed
        assert api.deletes == []

    async def test_cancelled_command_does_not_close_the_sandbox(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.exec_gate = Gate()
        async with asyncio.TaskGroup() as group:
            command = group.create_task(sandbox.exec(["slow"]))
            await api.exec_gate.wait_until_running()
            command.cancel()
        assert command.cancelled()
        api.exec_gate.release()
        assert await sandbox.exec(["retry"]) == ExecResult(output="ok", exit_code=0)
        assert len(api.creates) == 1
        assert [command["shellCommand"] for command in api.commands] == ["slow", "retry"]
        assert api.deletes == []


@pytest.mark.asyncio
class TestFileIO:
    async def test_upload_and_remove_under_workdir(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        path = PurePosixPath("data/hello world.bin")
        await sandbox.put_file(path, b"\x00world\xff")
        await sandbox.remove_file(path)
        api.remove_status = 404
        await sandbox.remove_file(path)

        assert api.uploads == [("/srv/data/hello world.bin", b"\x00world\xff")]
        assert api.removals == [{"path": "/srv/data/hello world.bin", "recursive": "false"}] * 2
        assert len(api.creates) == 1

    async def test_remove_propagates_other_errors(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.remove_status = 403
        with pytest.raises(DaytonaError, match="cannot remove"):
            await sandbox.remove_file(PurePosixPath("file"))

    async def test_rejects_absolute_paths_before_creation(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        path = PurePosixPath("/outside")
        with pytest.raises(ValueError, match="Absolute"):
            await sandbox.put_file(path, b"x")
        with pytest.raises(ValueError, match="Absolute"):
            await sandbox.remove_file(path)
        assert api.creates == []


@pytest.mark.asyncio
class TestLifecycle:
    @pytest.mark.parametrize("delete_status", [202, 404])
    async def test_context_exit_releases_the_sandbox_and_client(
        self, sandbox: DaytonaSandbox, api: DaytonaApi, delete_status: int
    ) -> None:
        api.delete_status = delete_status
        async with sandbox as opened:
            assert opened is sandbox and not sandbox.closed
            assert deepcopy(sandbox) is sandbox
            assert sandbox.sandbox_id == "sbx_1"
            assert api.deletes == []

        assert sandbox.closed
        assert sandbox.sandbox_id is None
        await sandbox.aclose()
        with pytest.raises(RuntimeError, match="DaytonaSandbox has been closed"):
            await sandbox.exec(["ls"])
        assert api.deletes == ["sbx_1"]
        # Observe the SDK's keep-alive connection closing before fixture teardown.
        _, pending = await asyncio.wait(api.connections, timeout=3)
        assert not pending

    async def test_concurrent_first_commands_share_one_creation(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.create_gate = Gate()
        async with asyncio.TaskGroup() as group:
            first = group.create_task(sandbox.exec(["ls"]))
            await api.create_gate.wait_until_running()
            second = group.create_task(sandbox.exec(["ls"]))
            await asyncio.sleep(0)  # Let the second command contend for the pending sandbox.
            api.create_gate.release()

        assert first.result() == second.result() == ExecResult(output="ok", exit_code=0)
        assert len(api.creates) == 1
        assert len(api.commands) == 2
        await sandbox.aclose()
        await sandbox.aclose()
        assert api.deletes == ["sbx_1"]


@pytest.mark.asyncio
class TestFailedCreation:
    @pytest.mark.parametrize(
        ("error", "expected"), [("queue_timed_out", QueueTimeoutError), ("boot_timed_out", SandboxTerminalStateError)]
    )
    @pytest.mark.parametrize("sandbox_status", ["queued", "failed"])
    async def test_sandbox_that_never_started_is_deleted(
        self, sandbox: DaytonaSandbox, api: DaytonaApi, sandbox_status: str, error: str, expected: type[Exception]
    ) -> None:
        api.sandbox_status, api.settled_status, api.error = sandbox_status, "failed", error
        with pytest.raises(expected, match=error):
            await sandbox.exec(["ls"])
        assert api.creates == [IsPartialDict({"create_timeout_seconds": 1})]
        assert api.deletes == ["sbx_1"]

        api.sandbox_status = api.settled_status = "running"
        assert await sandbox.exec(["ls"]) == ExecResult(output="ok", exit_code=0)
        assert len(set(api.keys)) == 2

    async def test_sandbox_still_queued_is_deleted(
        self, sandbox: DaytonaSandbox, api: DaytonaApi, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("ag2_extension.daytona.sandbox._GRACE", 0)
        api.sandbox_status = api.settled_status = "queued"
        with pytest.raises(DaytonaError, match="queued|time"):
            await sandbox.exec(["ls"])
        assert api.deletes == ["sbx_1"]

    async def test_cancelled_create_deletes_its_sandbox(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.create_gate = create = Gate()
        async with asyncio.TaskGroup() as group:
            command = group.create_task(sandbox.exec(["ls"]))
            await create.wait_until_running()
            api.create_gate = cleanup = Gate()
            command.cancel()
            await cleanup.wait_until_running()
            command.cancel()  # A second cancellation must not interrupt the cleanup.
            cleanup.release()
            create.release()
        assert command.cancelled()
        # The SDK never saw the response, so repeating the request finds the sandbox.
        assert len(api.keys) == 2 and len(set(api.keys)) == 1
        assert api.deletes == ["sbx_1"]

    async def test_cancellation_during_cleanup_is_not_lost(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.sandbox_status, api.error = "failed", "boot_timed_out"
        api.delete_gate = cleanup = Gate()
        async with asyncio.TaskGroup() as group:
            command = group.create_task(sandbox.exec(["ls"]))
            await cleanup.wait_until_running()
            command.cancel()
            cleanup.release()
        assert command.cancelled()
        assert api.deletes == ["sbx_1"]
        assert sandbox.sandbox_id is None

    @pytest.mark.parametrize("status", [500, 504])
    async def test_unclear_create_is_checked_again(self, sandbox: DaytonaSandbox, api: DaytonaApi, status: int) -> None:
        api.create_status = status
        with pytest.raises(DaytonaError, match="creation denied"):
            await sandbox.exec(["ls"])
        assert api.deletes == []
        api.create_status = 202
        assert await sandbox.exec(["ls"]) == ExecResult(output="ok", exit_code=0)
        assert len(set(api.keys)) == 1

    async def test_reached_limit_is_not_retried(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.create_status, api.code = 429, "LIMIT_EXCEEDED"
        with pytest.raises(LimitExceededError, match="creation denied"):
            await sandbox.exec(["ls"])
        assert len(api.creates) == 1

    async def test_failed_delete_blocks_a_second_sandbox(self, sandbox: DaytonaSandbox, api: DaytonaApi) -> None:
        api.sandbox_status, api.error, api.delete_status = "failed", "boot_timed_out", 403
        with pytest.raises(SandboxTerminalStateError):
            await sandbox.exec(["ls"])
        with pytest.raises(RuntimeError, match="sbx_1 failed to start and could not be deleted"):
            await sandbox.exec(["ls"])
        assert len(api.creates) == 1
        assert sandbox.sandbox_id == "sbx_1"
        api.delete_status = 202
