# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Offline unit tests for TenkiEnvironment; no requests leave the process."""

from copy import deepcopy
from pathlib import PurePosixPath
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from ag2 import Context, Variable
from ag2.tools import SandboxCodeTool, SandboxShellTool
from ag2.tools.sandbox import SandboxFactory, WorkdirAware
from ag2.tools.sandbox.adapter import ShellAdapter
from tenki import AsyncClient, CommandResult

from ag2_extension.tenki import TenkiEnvironment, TenkiResources
from ag2_extension.tenki.sandbox import TenkiSandbox


def _fake_remote() -> Any:
    pwd = CommandResult(argv=["/bin/pwd", "-P"], exit_code=0, stdout=b"/home/sandbox\n")
    result = CommandResult(argv=["python3"], exit_code=0, stdout=b"ok\n")
    return SimpleNamespace(
        id="sb-1",
        state="RUNNING",
        exec=AsyncMock(side_effect=lambda *argv, **_: pwd if argv == ("/bin/pwd", "-P") else result),
        fs=SimpleNamespace(
            write_bytes=AsyncMock(return_value=None),
            remove=AsyncMock(return_value=None),
        ),
        close_if_open=AsyncMock(return_value=None),
    )


def _fake_client(remote: Any, workspace_ids: tuple[str, ...] = ("workspace-1",)) -> Any:
    workspaces = tuple(SimpleNamespace(id=workspace_id, name="ws") for workspace_id in workspace_ids)
    identity = SimpleNamespace(workspaces=workspaces)
    return SimpleNamespace(
        auth_token="test",  # pragma: allowlist secret
        base_url="https://api.tenki.cloud",
        create=AsyncMock(return_value=remote),
        who_am_i=AsyncMock(return_value=identity),
        close=AsyncMock(return_value=None),
    )


def _patch_async_client(client: Any) -> Any:
    return patch("ag2_extension.tenki.environment.AsyncClient", return_value=client)


def test_satisfies_factory_protocol() -> None:
    factory: SandboxFactory = TenkiEnvironment(api_key="test")
    assert isinstance(factory, SandboxFactory)


def test_invalid_durations_rejected() -> None:
    with pytest.raises(ValueError, match="timeout"):
        TenkiEnvironment(timeout=0)
    with pytest.raises(ValueError, match="max_duration"):
        TenkiEnvironment(max_duration=0)


def test_declares_its_workdir_to_the_shell_tool() -> None:
    env = TenkiEnvironment(api_key="test", workdir="/home/tenki/project")

    assert isinstance(env, WorkdirAware)
    assert env.workdir == PurePosixPath("/home/tenki/project")
    assert SandboxShellTool(env).workdir == PurePosixPath("/home/tenki/project")


@pytest.mark.asyncio
class TestOpen:
    @pytest.mark.parametrize("token", ["tk_test", "lx_test"])
    async def test_sdk_accepts_both_key_prefixes(self, token: str) -> None:
        async with AsyncClient(auth_token=token, base_url="http://127.0.0.1:1") as client:
            assert client.auth_token == token

    async def test_default_home_is_scoped_before_open_and_resolved_once_per_session(self) -> None:
        remote = _fake_remote()
        with _patch_async_client(_fake_client(remote)):
            async with TenkiEnvironment(api_key="test") as factory:
                assert SandboxShellTool(factory).workdir == PurePosixPath("~")
                shell = ShellAdapter(factory, ignore=[])
                assert "Access denied" in await shell.run("cat ../note.txt")
                remote.exec.assert_not_awaited()
                async with factory.open() as sandbox:
                    assert sandbox.workdir == PurePosixPath("/home/sandbox")
                    await sandbox.put_file(PurePosixPath("note.txt"), b"ok")
                assert await shell.run("cat note.txt") == "ok"
                async with factory.open() as reused:
                    await reused.remove_file(PurePosixPath("note.txt"))

        assert remote.exec.await_count == 2
        assert remote.exec.await_args.kwargs["cwd"] == "/home/sandbox"
        remote.fs.write_bytes.assert_awaited_once_with("/home/sandbox/note.txt", b"ok")
        remote.fs.remove.assert_awaited_once_with("/home/sandbox/note.txt", recursive=False)

    async def test_open_yields_tenki_sandbox_with_bounded_lifecycle(self) -> None:
        remote = _fake_remote()
        client = _fake_client(remote)
        with _patch_async_client(client):
            factory = TenkiEnvironment(
                api_key="test",
                workspace_id="workspace-1",
                resources=TenkiResources(cpu_cores=2, memory_mb=4096, disk_size_gb=5),
                max_duration=600,
            )
            async with factory.open() as sandbox:
                assert isinstance(sandbox, TenkiSandbox)
            await factory.aclose()

        client.create.assert_awaited_once_with(
            wait=False,
            workspace_id="workspace-1",
            name="ag2",
            image=None,
            env={},
            cpu_cores=2,
            memory_mb=4096,
            disk_size_gb=5,
            allow_inbound=False,
            allow_outbound=True,
            max_duration=600,
            tags=["ag2"],
        )
        remote.close_if_open.assert_awaited_once()

    async def test_open_resolves_variables_from_context(self) -> None:
        remote = _fake_remote()
        client = _fake_client(remote)
        context = Context(
            stream=MagicMock(),
            variables={"tenki_key": "test", "tenki_workspace": "workspace-2"},
        )
        with _patch_async_client(client):
            factory = TenkiEnvironment(
                api_key=Variable("tenki_key"),
                workspace_id=Variable("tenki_workspace"),
            )
            async with factory.open(context):
                pass
            await factory.aclose()

        client.create.assert_awaited_once()
        assert client.create.await_args.kwargs["workspace_id"] == "workspace-2"

    async def test_open_missing_variable_raises_key_error(self) -> None:
        context = Context(stream=MagicMock(), variables={})
        factory = TenkiEnvironment(api_key="test", image=Variable("tenant_image"))
        with pytest.raises(KeyError, match="tenant_image"):
            async with factory.open(context):
                pass

    async def test_missing_context_for_variable_raises(self) -> None:
        factory = TenkiEnvironment(api_key=Variable("tenki_key"))
        with pytest.raises(RuntimeError, match="Variable but no Context"):
            async with factory.open():
                pass

    async def test_multiple_workspaces_requires_explicit_workspace(self) -> None:
        client = _fake_client(_fake_remote(), workspace_ids=("workspace-1", "workspace-2"))
        with _patch_async_client(client):
            factory = TenkiEnvironment(api_key="test")
            with pytest.raises(RuntimeError, match="multiple workspaces"):
                async with factory.open():
                    pass

        client.close.assert_awaited_once()

    async def test_open_reuses_sandbox_until_environment_close(self) -> None:
        remote = _fake_remote()
        client = _fake_client(remote)
        with _patch_async_client(client):
            factory = TenkiEnvironment(api_key="test", workspace_id="workspace-1")
            async with factory.open() as first:
                pass
            async with factory.open() as second:
                assert second is first
            remote.close_if_open.assert_not_awaited()
            await factory.aclose()
            await factory.aclose()

        client.create.assert_awaited_once()
        remote.close_if_open.assert_awaited_once()

    async def test_code_environment_runs_python3(self) -> None:
        remote = _fake_remote()
        client = _fake_client(remote)
        with _patch_async_client(client):
            factory = TenkiEnvironment(api_key="test", workspace_id="workspace-1")
            tool = SandboxCodeTool(factory.code_environment())
            result = await tool.environment.run("print('ok')", "python")
            await factory.aclose()

        assert result.output == "ok"
        assert remote.exec.await_args.args[:2] == ("python3", "-c")


class TestDeepcopy:
    def test_environment_deepcopy_returns_same_instance(self) -> None:
        env = TenkiEnvironment(api_key="test")
        assert deepcopy(env) is env

    def test_sandbox_deepcopy_returns_same_instance(self) -> None:
        sandbox = TenkiSandbox(client=_fake_client(_fake_remote()), create_options={})
        assert deepcopy(sandbox) is sandbox

    def test_tool_backed_by_environment_is_deepcopyable(self) -> None:
        tool = SandboxShellTool(TenkiEnvironment(api_key="test"))
        assert isinstance(deepcopy(tool), SandboxShellTool)
