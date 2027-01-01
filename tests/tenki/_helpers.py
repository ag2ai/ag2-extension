# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from tenki import CommandResult


def _fake_remote(
    *,
    home: str = "/home/tenki",
    result: CommandResult | None = None,
    state: str = "RUNNING",
) -> Any:
    pwd = CommandResult(argv=["/bin/pwd", "-P"], exit_code=0, stdout=f"{home}\n".encode())
    command_result = result or CommandResult(argv=["echo", "ok"], exit_code=0, stdout=b"ok\n")
    return SimpleNamespace(
        id="sb-1",
        state=state,
        wait_ready=AsyncMock(return_value=None),
        exec=AsyncMock(side_effect=lambda *argv, **_: pwd if argv == ("/bin/pwd", "-P") else command_result),
        fs=SimpleNamespace(
            write_bytes=AsyncMock(return_value=None),
            remove=AsyncMock(return_value=None),
        ),
        close_if_open=AsyncMock(return_value=None),
    )


def _fake_client(remote: Any, workspace_ids: tuple[str, ...] = ("workspace-1",)) -> Any:
    workspaces = tuple(SimpleNamespace(id=workspace_id, name="ws") for workspace_id in workspace_ids)
    return SimpleNamespace(
        auth_token="tk_test",  # pragma: allowlist secret
        base_url="http://127.0.0.1:1",
        create=AsyncMock(return_value=remote),
        who_am_i=AsyncMock(return_value=SimpleNamespace(workspaces=workspaces)),
        close=AsyncMock(return_value=None),
    )
