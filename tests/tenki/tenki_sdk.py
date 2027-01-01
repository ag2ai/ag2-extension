# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from pathlib import PurePosixPath
from unittest.mock import call, patch

import pytest
from ag2 import Context, Variable
from ag2.tools.sandbox.adapter import ShellAdapter
from tenki import AsyncClient

from ag2_extension.tenki import TenkiEnvironment
from tests.tenki._helpers import _fake_remote


@pytest.mark.asyncio
class TestGuestHome:
    @pytest.mark.parametrize(("token", "home"), [("tk_test", "/home/tenki"), ("lx_test", "/home/sandbox")])
    async def test_shell_and_files_share_the_session_home(self, token: str, home: str) -> None:
        remote = _fake_remote(home=home)
        factory = TenkiEnvironment(api_key=token, api_url="http://127.0.0.1:1", workspace_id="ws")
        shell = ShellAdapter(factory, ignore=[])
        # Let the SDK validate the key, but never provision a cloud sandbox.
        with patch.object(AsyncClient, "create", return_value=remote) as create:
            async with factory:
                assert shell.workdir == PurePosixPath("~")
                assert "Access denied" in await shell.run("cat ../note.txt")
                create.assert_not_awaited()
                async with factory.open() as sandbox:
                    assert sandbox.workdir == PurePosixPath(home)
                    await sandbox.put_file(PurePosixPath("note.txt"), b"ok")
                assert await shell.run("cat note.txt") == "ok"
                assert await shell.run(f"cat {home}/note.txt") == "ok"
                assert "Access denied" in await shell.run("cat ../note.txt")
                async with factory.open() as reused:
                    await reused.remove_file(PurePosixPath("note.txt"))

        assert shell.workdir == PurePosixPath("~")
        create.assert_awaited_once()
        assert remote.exec.await_args_list == [
            call("/bin/pwd", "-P", cwd=".", timeout=60),
            call("cat", "note.txt", cwd=home, env=None, timeout=60),
            call("cat", f"{home}/note.txt", cwd=home, env=None, timeout=60),
        ]
        remote.fs.write_bytes.assert_awaited_once_with(f"{home}/note.txt", b"ok")
        remote.fs.remove.assert_awaited_once_with(f"{home}/note.txt", recursive=False)

    async def test_context_dependent_factory_keeps_session_homes_separate(self, context: Context) -> None:
        factory = TenkiEnvironment(api_key="lx_test", api_url="http://127.0.0.1:1", workspace_id=Variable("workspace"))
        shell = ShellAdapter(factory, ignore=[])
        remotes = [_fake_remote(home="/home/tenki"), _fake_remote(home="/home/sandbox")]
        with patch.object(AsyncClient, "create", side_effect=remotes):
            async with factory:
                context.variables["workspace"] = "first"
                async with factory.open(context) as first:
                    assert first.workdir == PurePosixPath("/home/tenki")
                context.variables["workspace"] = "second"
                assert shell.workdir == PurePosixPath("~")
                assert "Access denied" in await shell.run("cat /home/tenki/note.txt", context=context)
                async with factory.open(context) as second:
                    assert second.workdir == PurePosixPath("/home/sandbox")
                assert shell.workdir == PurePosixPath("~")
