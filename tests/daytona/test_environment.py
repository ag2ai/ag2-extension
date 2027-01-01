# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from copy import deepcopy
from pathlib import PurePosixPath

import pytest

pytest.importorskip("daytona")

from ag2 import Agent, Context, Variable
from ag2.events import ModelRequest, TextInput, ToolCallEvent
from ag2.testing import Gate, TestConfig, TrackingConfig
from ag2.tools import SandboxCodeTool, SandboxShellTool
from ag2.tools.sandbox import ExecResult, SandboxFactory
from daytona import DEFAULT_V2_API_URL, DaytonaError, DaytonaTimeoutError
from daytona.v2 import ImageBuilder, ImageNotFoundError
from dirty_equals import IsInt, IsPartialDict

from ag2_extension.daytona import DaytonaEnvironment, DaytonaResources
from ag2_extension.daytona.sandbox import DaytonaSandbox
from tests._helpers import assert_tool_round
from tests.daytona._helpers import DaytonaApi

LIFECYCLE = {"timeout_seconds": 86400, "on_timeout": "delete", "idle_expiry_seconds": -1}


class TestConstruction:
    def test_snapshot_and_image_mutually_exclusive(self) -> None:
        with pytest.raises(ValueError, match="snapshot.*image"):
            DaytonaEnvironment(snapshot="snap", image="python:3.12")

    @pytest.mark.parametrize("name", ["timeout", "create_timeout", "lifetime"])
    def test_invalid_seconds_rejected(self, name: str) -> None:
        with pytest.raises(ValueError, match=f"`{name}`"):
            DaytonaEnvironment(**{name: 0})  # type: ignore[arg-type]

    def test_tool_copy_shares_the_factory(self) -> None:
        factory: SandboxFactory = DaytonaEnvironment(api_key="test", image="python:3.12")
        assert isinstance(factory, SandboxFactory)
        assert deepcopy(factory) is factory
        assert isinstance(deepcopy(SandboxShellTool(factory)), SandboxShellTool)


@pytest.mark.asyncio
class TestOpen:
    async def test_resolves_image_resources_and_credentials(self, api: DaytonaApi, context: Context) -> None:
        context.variables.update({
            "key": "tenant-key",
            "region": "eu",
            "tenant_image": "python:3.11",
            "env": {"MODE": "dev"},
        })
        async with (
            DaytonaEnvironment(
                api_url=DEFAULT_V2_API_URL,
                api_key=Variable("key"),
                target=Variable("region"),
                image=Variable("tenant_image"),
                env_vars=Variable("env"),
                resources=DaytonaResources(cpu=1, memory=4, disk=10),
                workdir="/srv",
                timeout=15,
                create_timeout=120,
                lifetime=3600,
            ) as factory,
            factory.open(context) as sandbox,
        ):
            assert isinstance(sandbox, DaytonaSandbox)
            assert sandbox.workdir == PurePosixPath("/srv")
            assert await sandbox.exec(["echo", "ok"]) == ExecResult(output="ok", exit_code=0)

        assert api.credentials == ["Bearer tenant-key"]
        assert api.images == [
            {
                "source": {"type": "registry", "ref": "python:3.11"},
                "region_id": "eu-central",
                "create_timeout_seconds": IsInt(gt=60, le=120),
            }
        ]
        assert api.creates == [
            {
                "image": "img_1",
                "env": {"MODE": "dev"},
                "region_id": "eu",
                "cpu": 0.5,
                "cores_max": 0.5,
                "memory_mib": 4096,
                "memory_max_mib": 4096,
                "disk_mib": 10240,
                "lifecycle_policy": {**LIFECYCLE, "timeout_seconds": 3600},
                "create_timeout_seconds": IsInt(gt=60, le=120),
                "wait_seconds": IsInt(gt=60, le=120),
            }
        ]
        assert api.commands == [IsPartialDict({"shellCommand": "echo ok", "timeoutMs": 15000})]
        assert api.deletes == ["sbx_1"]

    @pytest.mark.parametrize(
        ("snapshot", "source"),
        [(None, {}), ("my-snapshot", {"image": "my-snapshot"}), ("team/app:1.0", {"image": "team/app:1.0"})],
    )
    async def test_snapshots_are_image_names(
        self,
        api: DaytonaApi,
        context: Context,
        snapshot: str | None,
        source: dict[str, str],
    ) -> None:
        context.variables["snapshot"] = snapshot
        async with (
            DaytonaEnvironment(
                api_url=DEFAULT_V2_API_URL,
                api_key="test",
                target="us",
                snapshot=Variable("snapshot"),
                resources=DaytonaResources(memory=2),
            ) as factory,
            factory.open(context) as sandbox,
        ):
            assert sandbox.workdir == PurePosixPath("/workspace")

        assert api.credentials == ["Bearer test"]
        assert api.images == []
        assert api.creates == [
            {
                **source,
                "region_id": "us",
                "memory_mib": 2048,
                "memory_max_mib": 2048,
                "lifecycle_policy": LIFECYCLE,
                "create_timeout_seconds": IsInt(gt=240, le=300),
                "wait_seconds": IsInt(gt=240, le=300),
            }
        ]

    async def test_distinct_snapshot_names_do_not_share_state(self, api: DaytonaApi, context: Context) -> None:
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL, api_key="test", target="us", snapshot=Variable("snapshot")
        ) as factory:
            context.variables["snapshot"] = "team/app:1.0"
            async with factory.open(context) as first:
                context.variables["snapshot"] = "team-app-1.0"
                async with factory.open(context) as second:
                    assert second is not first
        assert [request["image"] for request in api.creates] == ["team/app:1.0", "team-app-1.0"]

    async def test_builds_an_image(self, api: DaytonaApi) -> None:
        image = ImageBuilder.from_registry("python:3.12").run_commands("pip install polars")
        async with (
            DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us-east", image=image) as factory,
            factory.open(),
        ):
            pass
        [build] = api.images
        assert "RUN pip install polars" in str(build["dockerfile"])
        assert build["region_id"] == "us-east"
        assert api.creates == [IsPartialDict({"image": "img_1"})]

    async def test_image_build_uses_creation_budget(self, api: DaytonaApi) -> None:
        api.build_gate = Gate()
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL, api_key="test", target="us", image="python:3.12", create_timeout=1
        ) as factory:
            async with asyncio.timeout(5):
                with pytest.raises(DaytonaTimeoutError, match="timed out"):
                    async with factory.open():
                        pytest.fail("created a sandbox after the deadline")
        assert len(api.images) == 1
        assert api.creates == []

    async def test_failed_image_starts_no_sandbox(self, api: DaytonaApi) -> None:
        api.image_status = "failed"
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL, api_key="test", target="us", image="python:3.12"
        ) as factory:
            with pytest.raises(DaytonaError, match="img_1: pip failed"):
                async with factory.open():
                    pass
        assert api.creates == []

    @pytest.mark.parametrize(
        ("source", "message"),
        [
            ({"snapshot": "team/app:1.0"}, "'team/app:1.0'.*pulled, built or captured on v2.*as `image` instead"),
            ({"image": "python:3.12"}, "^creation denied"),
        ],
    )
    async def test_snapshot_that_v2_cannot_start_is_explained(
        self, api: DaytonaApi, source: dict[str, str], message: str
    ) -> None:
        api.create_status, api.code = 404, "IMAGE_NOT_FOUND"
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL,
            api_key="test",
            target="us",
            **source,  # type: ignore[arg-type]
        ) as factory:
            with pytest.raises(ImageNotFoundError, match=message):
                async with factory.open():
                    pass
        assert len(api.creates) == 1
        assert api.deletes == []

    async def test_resolved_snapshot_and_image_conflict(self, api: DaytonaApi, context: Context) -> None:
        context.variables["image"] = "python:3.12"
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL, api_key="test", target="us", snapshot="snap", image=Variable("image")
        ) as factory:
            with pytest.raises(ValueError, match="snapshot.*image"):
                async with factory.open(context):
                    pass
        assert api.creates == []

    @pytest.mark.parametrize("url", ["https://app.daytona.io/api/", "https://api.daytona.com"])
    @pytest.mark.filterwarnings("error::DeprecationWarning")
    async def test_cloud_urls_use_v2(self, api: DaytonaApi, url: str) -> None:
        async with DaytonaEnvironment(api_url=url, api_key="test", target="us") as factory, factory.open():
            assert api.credentials == ["Bearer test"]

    @pytest.mark.parametrize("name", ["api_key", "api_url", "target", "snapshot", "image", "env_vars"])
    async def test_missing_variable(self, api: DaytonaApi, context: Context, name: str) -> None:
        async with DaytonaEnvironment(**{name: Variable("missing")}) as factory:  # type: ignore[arg-type]
            with pytest.raises(KeyError, match="missing"):
                async with factory.open(context):
                    pass
        assert api.creates == []

    @pytest.mark.parametrize("name", ["api_key", "api_url", "target", "snapshot", "image"])
    async def test_variable_without_context(self, api: DaytonaApi, name: str) -> None:
        async with DaytonaEnvironment(**{name: Variable("value")}) as factory:  # type: ignore[arg-type]
            with pytest.raises(RuntimeError, match="Variable but no Context"):
                async with factory.open():
                    pass
        assert api.creates == []

    async def test_failed_creation_can_be_retried(self, api: DaytonaApi) -> None:
        api.create_status = 403
        async with DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us") as factory:
            with pytest.raises(DaytonaError, match="creation denied"):
                async with factory.open():
                    pass
            assert len(api.creates) == 1
            assert api.deletes == []
            api.create_status = 202
            async with factory.open() as sandbox:
                assert not sandbox.closed
        assert len(set(api.keys)) == len(api.creates) == 2
        assert api.deletes == ["sbx_2"]


@pytest.mark.asyncio
class TestLifecycle:
    async def test_reuses_sandbox_by_resolved_environment_until_close(self, api: DaytonaApi, context: Context) -> None:
        async with DaytonaEnvironment(
            api_url=DEFAULT_V2_API_URL, api_key="test", target="us", image="python:3.12", env_vars=Variable("env")
        ) as factory:
            context.variables["env"] = {"MODE": "a", "LANG": "C"}
            async with factory.open(context) as first:
                assert await first.exec(["ls"]) == ExecResult(output="ok", exit_code=0)
            assert not first.closed
            context.variables["env"] = {"MODE": "b", "LANG": "C"}
            async with factory.open(context) as second:
                assert second is not first
            context.variables["env"] = {"LANG": "C", "MODE": "a"}
            async with factory.open(context) as reopened:
                assert reopened is first
            assert api.deletes == []

        await factory.aclose()
        assert first.closed and second.closed
        assert [body["env"] for body in api.creates] == [{"MODE": "a", "LANG": "C"}, {"MODE": "b", "LANG": "C"}]
        assert api.deletes == ["sbx_1", "sbx_2"]

    async def test_explicitly_closed_sandbox_is_replaced(self, api: DaytonaApi) -> None:
        async with DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us") as factory:
            async with factory.open() as first:
                await first.aclose()
            assert api.deletes == ["sbx_1"]
            async with factory.open() as second:
                assert second is not first and not second.closed
        assert api.deletes == ["sbx_1", "sbx_2"]

    @pytest.mark.parametrize("read_status", [200, 404])
    async def test_expired_sandbox_is_reported_then_replaced(self, api: DaytonaApi, read_status: int) -> None:
        api.read_status = read_status
        async with DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us") as factory:
            async with factory.open() as first:
                api.expired.add("sbx_1")
                result = await first.exec(["ls"])
            assert result.exit_code == 1
            assert result.output.startswith("The Daytona sandbox and its files are gone")
            async with factory.open() as second:
                assert await second.exec(["ls"]) == ExecResult(output="ok", exit_code=0)
                api.expired.add("sbx_2")
                with pytest.raises(DaytonaError, match="unknown sandbox"):
                    await second.put_file(PurePosixPath("file"), b"x")
            async with factory.open() as third:
                assert third.sandbox_id == "sbx_3"

    async def test_remove_reports_expired_sandbox_then_open_replaces_it(self, api: DaytonaApi) -> None:
        async with DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us") as factory:
            async with factory.open() as first:
                api.expired.add("sbx_1")
                with pytest.raises(DaytonaError, match="unknown sandbox"):
                    await first.remove_file(PurePosixPath("file"))
            async with factory.open() as second:
                assert second.sandbox_id == "sbx_2"

    async def test_close_retries_a_failed_delete(self, api: DaytonaApi) -> None:
        async with (
            DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key="test", target="us") as factory,
            factory.open() as sandbox,
        ):
            api.delete_status = 403
            try:
                await factory.aclose()
                assert sandbox.closed and sandbox.sandbox_id == "sbx_1"
            finally:
                api.delete_status = 202
        await factory.aclose()
        assert sandbox.sandbox_id is None
        assert api.deletes == ["sbx_1", "sbx_1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("call", "command", "output", "exit_code", "expected"),
    [
        (
            ToolCallEvent("run_code", arguments='{"code":"print(42)","language":"python"}'),
            "python -c 'print(42)'",
            "42",
            0,
            "42",
        ),
        (
            ToolCallEvent("run_shell_command", arguments='{"command":"cat missing"}'),
            "sh -c 'cat missing'",
            "not found",
            1,
            "not found\n[exit code: 1]",
        ),
    ],
    ids=["python", "shell-failure"],
)
async def test_agent_receives_daytona_result(
    api: DaytonaApi, context: Context, call: ToolCallEvent, command: str, output: str, exit_code: int, expected: str
) -> None:
    api.output, api.outcome["exitCode"] = output, exit_code
    config = TrackingConfig(TestConfig(call, "done"))
    async with DaytonaEnvironment(api_url=DEFAULT_V2_API_URL, api_key=Variable("key"), target="us") as factory:
        code, shell = SandboxCodeTool(factory), SandboxShellTool(factory)
        schemas = (*await code.schemas(context), *await shell.schemas(context))
        agent = Agent("tester", config=config, tools=[code, shell])
        reply = await agent.ask("Run it", variables={"key": "agent-key"})

    assert reply.body == "done"
    first, follow_up = config.calls
    assert first.tools == follow_up.tools == schemas
    assert first.messages == (ModelRequest([TextInput("Run it")]),)
    assert_tool_round(first, follow_up, call, expected)
    assert api.credentials == ["Bearer agent-key"]
    assert api.commands == [IsPartialDict({"shellCommand": command, "timeoutMs": 60000})]
    assert api.deletes == ["sbx_1"]
