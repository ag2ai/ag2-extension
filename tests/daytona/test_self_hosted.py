# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from pathlib import PurePosixPath

import pytest

pytest.importorskip("daytona")

from ag2 import Context, Variable
from ag2.testing import Gate
from ag2.tools.sandbox import ExecResult
from daytona import DEFAULT_V2_API_URL, DaytonaError, DaytonaTimeoutError
from daytona.v0 import Image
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
            "autoStopInterval": 0,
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
        DaytonaEnvironment(
            api_key="test", api_url=Variable("url"), snapshot="native", resources=DaytonaResources(cpu=2)
        ) as factory,
    ):
        other.sandbox_fields = {"kvm": True}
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
    assert "cpu" not in local.creates[0]
    assert local.reads == other.reads == ["sb-1"]
    assert local.deletes == other.deletes == ["sb-1"]


@pytest.mark.parametrize(("field", "value"), [("kvm", None), ("kvm", "false"), ("env", 123)])
async def test_invalid_sandbox_response_is_not_accepted(local: DaytonaApi, field: str, value: object) -> None:
    local.sandbox_fields = {field: value}
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        with pytest.raises(DaytonaError, match=field):
            async with factory.open():
                pass
        assert local.expired == {"sb-1"}
    assert local.deletes == ["sb-1"]


async def test_invalid_refresh_during_start_still_deletes_the_sandbox(local: DaytonaApi) -> None:
    local.read_gate = Gate()
    local.delete_status = 204
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        opening = asyncio.create_task(factory.open().__aenter__())
        try:
            await local.read_gate.wait_until_running()
            local.sandbox_fields = {"kvm": None}
        finally:
            local.read_gate.release()
        with pytest.raises(DaytonaError, match="kvm"):
            await opening
        assert local.expired == {"sb-1"}
    assert local.deletes == ["sb-1"]


async def test_start_failure_is_cleaned_up_before_retry(local: DaytonaApi) -> None:
    local.settled_status, local.error = "error", "runner unavailable"
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        with pytest.raises(DaytonaError, match="runner unavailable"):
            async with factory.open():
                pass
        assert local.deletes == ["sb-1"]
        local.settled_status, local.error = "started", None
        async with factory.open() as sandbox:
            assert sandbox.sandbox_id == "sb-2"
    assert local.deletes == ["sb-1", "sb-2"]


async def test_start_timeout_deletes_the_pending_sandbox(local: DaytonaApi) -> None:
    local.settled_status = "creating"
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key", create_timeout=1) as factory:
        with pytest.raises(DaytonaTimeoutError):
            async with factory.open():
                pass
        assert local.deletes == ["sb-1"]
    assert len(local.creates) == 1
    assert local.deletes == ["sb-1"]


async def test_cancelled_start_blocks_replacement_until_deleted(local: DaytonaApi) -> None:
    local.read_gate = Gate()
    local.delete_status = 403
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        try:
            async with asyncio.TaskGroup() as group:
                opening = group.create_task(factory.open().__aenter__())
                await local.read_gate.wait_until_running()
                opening.cancel()
            assert opening.cancelled()
            assert local.deletes == ["sb-1"]
            with pytest.raises(RuntimeError, match="sb-1 failed to start and could not be deleted"):
                async with factory.open():
                    pass
            assert len(local.creates) == 1
        finally:
            local.read_gate.release()
            local.delete_status = 200
    assert local.expired == {"sb-1"}


@pytest.mark.parametrize(("status", "message"), [(403, "creation denied"), (307, "(?i)redirect")])
async def test_failed_self_hosted_create_never_falls_back_to_cloud(
    api: DaytonaApi, local: DaytonaApi, status: int, message: str
) -> None:
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key") as factory:
        local.create_status = status
        with pytest.raises(DaytonaError, match=message):
            async with factory.open():
                pass
    assert local.credentials == ["Bearer local-key"]
    assert local.commands == []
    assert local.deletes == []
    assert api.credentials == []


async def test_v0_image_rejected_before_connecting(local: DaytonaApi) -> None:
    image = Image.debian_slim("3.12").pip_install("pandas")
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key", image=image) as factory:  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="registry reference.*snapshot"):
            async with factory.open():
                pass
    assert local.credentials == []


async def test_non_string_image_from_context_rejected_before_connecting(local: DaytonaApi, context: Context) -> None:
    context.variables["image"] = {"ref": "python:3.12"}
    async with DaytonaEnvironment(api_url=local.url, api_key="local-key", image=Variable("image")) as factory:
        with pytest.raises(ValueError, match="registry reference.*snapshot"):
            async with factory.open(context):
                pass
    assert local.credentials == []


async def test_v2_builder_rejected_before_connecting(api: DaytonaApi) -> None:
    image = ImageBuilder.from_registry("python:3.12")
    async with DaytonaEnvironment(api_url=api.url, api_key="local-key", image=image) as factory:
        with pytest.raises(ValueError, match="ImageBuilder.*v2"):
            async with factory.open():
                pass
    assert api.credentials == []
