# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from pathlib import PurePosixPath

import pytest

pytest.importorskip("daytona")

from ag2 import Context, Variable
from ag2.tools.sandbox import ExecResult
from daytona import DEFAULT_V2_API_URL, DaytonaError
from daytona.v2 import ImageBuilder
from dirty_equals import IsPartialDict

from ag2_extension.daytona import DaytonaEnvironment, DaytonaResources
from tests.daytona._helpers import DaytonaApi, self_hosted

pytestmark = pytest.mark.asyncio


@pytest.mark.filterwarnings("error:.*api_url.*:DeprecationWarning")
async def test_custom_url_uses_v0_alongside_cloud(api: DaytonaApi, local: DaytonaApi) -> None:
    async with (
        DaytonaEnvironment(
            api_key="local-key",
            api_url=f"{local.url}/",
            target="local",
            image="python:3.12",
            env_vars={"MODE": "dev"},
            resources=DaytonaResources(cpu=2, memory=4, disk=10),
        ) as factory,
        DaytonaEnvironment(api_key="cloud-key", api_url=DEFAULT_V2_API_URL) as cloud,
        factory.open() as first,
        cloud.open() as second,
    ):
        local_result, cloud_result = await asyncio.gather(first.exec(["ls"], env={"TEST": "yes"}), second.exec(["ls"]))
        assert local_result == ExecResult("self-hosted", 0)
        assert cloud_result == ExecResult("ok", 0)
        await first.put_file(PurePosixPath("file"), b"content")
        await first.remove_file(PurePosixPath("file"))
    assert api.credentials == ["Bearer cloud-key"]
    assert local.credentials == ["Bearer local-key"]
    assert local.creates == [
        IsPartialDict({
            "buildInfo": {"dockerfileContent": "FROM python:3.12\n"},
            "target": "local",
            "env": {"MODE": "dev"},
            "cpu": 2,
            "memory": 4,
            "disk": 10,
        })
    ]
    assert local.commands == [IsPartialDict({"command": "ls", "envs": {"TEST": "yes"}})]
    assert local.uploads == [("/workspace/file", b"content")]
    assert local.removals == [IsPartialDict({"path": "/workspace/file"})]
    assert local.deletes == ["sb-1"]
    assert api.deletes == ["sbx_1"]


async def test_url_variable_separates_servers(local: DaytonaApi, context: Context) -> None:
    async with (
        self_hosted() as other,
        DaytonaEnvironment(api_key="test", api_url=Variable("url"), snapshot="native") as factory,
    ):
        context.variables["url"] = local.url
        async with factory.open(context) as first:
            pass
        context.variables["url"] = other.url
        async with factory.open(context) as second:
            assert second is not first
        context.variables["url"] = local.url
        async with factory.open(context) as reopened:
            assert reopened is first
    assert local.creates == other.creates == [IsPartialDict({"snapshot": "native"})]
    assert local.deletes == other.deletes == ["sb-1"]


async def test_failed_self_hosted_create_never_falls_back_to_cloud(api: DaytonaApi, local: DaytonaApi) -> None:
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        local.create_status = 403
        with pytest.raises(DaytonaError, match="creation denied"):
            async with factory.open():
                pass
    assert local.credentials == ["Bearer local-key"]
    assert api.credentials == []


async def test_v2_builder_rejected_before_connecting(api: DaytonaApi) -> None:
    image = ImageBuilder.from_registry("python:3.12")
    async with DaytonaEnvironment(api_url=api.url, api_key="local-key", image=image) as factory:
        with pytest.raises(ValueError, match="ImageBuilder.*v2"):
            async with factory.open():
                pass
    assert api.credentials == []
