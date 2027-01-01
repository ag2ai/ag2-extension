# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
import os
import sys

import pytest

pytest.importorskip("daytona")

from ag2.tools.sandbox import ExecResult
from aiohttp.test_utils import TestServer
from dirty_equals import IsPartialDict

from ag2_extension.daytona import DaytonaEnvironment
from tests._helpers import run_module
from tests.daytona._helpers import DaytonaApi, self_hosted

pytestmark = pytest.mark.asyncio


def _sdk_env() -> dict[str, str]:
    return {"DAYTONA_OTEL_ENABLED": "false", "OTEL_SDK_DISABLED": "true", "NO_PROXY": "127.0.0.1"}


def _only_local_daytona(event: str, args: tuple[object, ...]) -> None:
    if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
        raise RuntimeError("Daytona must not resolve external hosts")
    if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] != "127.0.0.1":
        raise RuntimeError("Daytona must use the loopback test server")


async def test_explicit_url_overrides_daytona_api_url() -> None:
    async with self_hosted() as default, self_hosted() as override:
        stderr = await asyncio.to_thread(
            run_module,
            __name__,
            "self-hosted",
            override.url,
            env={
                **_sdk_env(),
                "DAYTONA_API_URL": default.url,
                "DAYTONA_API_KEY": "default-key",
                "DAYTONA_TARGET": "us",
            },
        )
    assert "Unclosed client session" not in stderr
    assert "Unclosed connector" not in stderr
    assert default.credentials == ["Bearer default-key"]
    assert override.credentials == ["Bearer override-key"]
    assert default.creates == [IsPartialDict({"target": "us"})]
    assert override.creates == [IsPartialDict({"target": "eu"})]
    assert default.deletes == override.deletes == ["sb-1"]


async def _open_both_servers(url: str) -> None:
    default = DaytonaEnvironment()
    async with (
        DaytonaEnvironment(api_key="override-key", api_url=url, target="eu") as override,
        default.open(),
        override.open(),
    ):
        pass
    # Leave the default sandbox to atexit, with its original endpoint and key.
    os.environ["DAYTONA_API_URL"] = url
    os.environ.pop("DAYTONA_API_KEY")


async def test_exit_deletes_a_sandbox_left_open(api: DaytonaApi) -> None:
    await asyncio.to_thread(
        run_module,
        __name__,
        "atexit",
        env={**_sdk_env(), "DAYTONA_V2_API_URL": api.url, "DAYTONA_API_KEY": "ambient-key", "DAYTONA_TARGET": "us"},
    )
    assert api.credentials == ["Bearer ambient-key"]
    assert api.creates == [IsPartialDict({"region_id": "us"})]
    assert api.commands == [IsPartialDict({"shellCommand": "ls", "timeoutMs": 60000})]
    assert api.deletes == ["sbx_1"]


async def _leave_a_sandbox_open() -> None:
    original = os.environ["DAYTONA_V2_API_URL"]
    factory = DaytonaEnvironment()
    async with factory.open() as first:
        assert await first.exec(["ls"]) == ExecResult("ok", 0)

    other = DaytonaApi()
    async with TestServer(other.app(), host="127.0.0.1") as server:
        other.url = str(server.make_url("")).rstrip("/")
        os.environ["DAYTONA_V2_API_URL"] = other.url
        async with factory.open() as second:
            assert second is not first
            await second.aclose()
        assert other.deletes == ["sbx_1"]
        os.environ["DAYTONA_V2_API_URL"] = f"{original}/"
        async with factory.open() as reopened:
            assert reopened is first
    # Cleanup must use the original endpoint and credentials, not later environment changes.
    os.environ["DAYTONA_V2_API_URL"] = other.url
    os.environ.pop("DAYTONA_API_KEY")


if __name__ == "__main__":
    sys.addaudithook(_only_local_daytona)
    match sys.argv[1:]:
        case ["self-hosted", url]:
            asyncio.run(_open_both_servers(url))
        case ["atexit"]:
            asyncio.run(_leave_a_sandbox_open())
        case _:
            raise SystemExit("Expected 'self-hosted URL' or 'atexit'")
