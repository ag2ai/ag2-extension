# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
import json
from typing import TYPE_CHECKING

import pytest
from ag2 import Agent, MemoryStream
from ag2.events import ModelMessage, ModelRequest, ModelResponse, TextInput, ToolCallEvent, ToolResult
from ag2.testing import Gate, TestConfig, TrackingConfig
from dirty_equals import IsPartialDict
from loom import Agent as LoomAgent
from loom.errors import AuthInsufficient
from loom.session_protection import AutomaticCaptureSuppressed, SessionProtection, observation_scope

from ag2_extension.loom import (
    LoomMemory,
    LoomMemoryHit,
    LoomMemoryToolkit,
    LoomRecallPolicy,
    LoomSaveResponse,
    LoomSearchResponse,
)
from tests._helpers import assert_tool_round

from ._helpers import RECALL_HEADER, invoke

if TYPE_CHECKING:
    from pathlib import Path

    import respx
    from ag2 import Context

_BASE_URL = "http://127.0.0.1:7777"


async def _run_until_cancelled(memory: LoomMemory, config: TrackingConfig) -> None:
    async with memory:
        assistant = Agent("assistant", config=config, middleware=[LoomRecallPolicy(memory)])
        await assistant.ask("deploy?")


@pytest.mark.asyncio
class TestLoomSDK:
    @pytest.mark.respx(assert_all_called=False)
    async def test_real_client_registration_and_recall(self, respx_mock: "respx.MockRouter") -> None:
        # The SDK swallows failures from implicit runs, including unmatched mock requests.
        respx_mock.post(f"{_BASE_URL}/v1/run.begin").respond(json={"run_id": "unexpected"})
        respx_mock.post(f"{_BASE_URL}/v1/run.complete").respond(json={})
        hit = {
            "memory_key": "day",
            "memory_type": "semantic",
            "content_excerpt": "  Tuesday\n",
            "distance": 0.9,
            "similarity": 0.1,
            "below_threshold": True,
        }
        search = respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(json={"results": [hit], "abstain": True})
        save = respx_mock.post(f"{_BASE_URL}/v1/memory.set").respond(json={"version": 1})
        async with LoomMemory(
            org="acme",
            namespace="support",
            base_url=_BASE_URL,
            api_key="test",
            user_id="alice",
            tags=["ops"],
            top_k=3,
            honour_abstain=False,
        ) as memory:
            toolkit = LoomMemoryToolkit(memory)
            config = TrackingConfig(TestConfig("done"))
            assistant = Agent("assistant", config=config, tools=[toolkit], middleware=[LoomRecallPolicy(memory)])
            await assistant.ask("deploy?")
            [call] = config.calls
            assert call.messages == (ModelRequest([TextInput("deploy?")]),)
            assert call.prompt == (RECALL_HEADER + r'"  Tuesday\n"',)
            await invoke(
                toolkit,
                "loom_search",
                {"query": "deploy?"},
                expected=LoomSearchResponse("deploy?", True, [LoomMemoryHit("day", "  Tuesday\n", 0.1)]),
            )
            await invoke(
                toolkit,
                "loom_save",
                {"memory_key": "day", "value": "Tuesday", "files": []},
                expected=LoomSaveResponse("day", version=1),
            )

        await memory.close()
        with pytest.raises(RuntimeError, match="closed"):
            await invoke(toolkit, "loom_search", {"query": "deploy?"})

        # LOOM_AUTO_RUN=1 in this process must not add run.begin or run.complete.
        assert [c.request.url.path for c in respx_mock.calls] == [
            "/v1/memory.search",
            "/v1/memory.search",
            "/v1/memory.set",
        ]
        recall, explicit = search.calls
        for call in (recall, explicit):
            assert json.loads(call.request.content) == IsPartialDict({
                "query": "deploy?",
                "org": "acme",
                "namespace": "support",
                "user_id": "alice",
                "tags": ["ops"],
                "top_k": 3,
                "auto_touch": False,
                "namespace_scope": "this",
            })
        [write] = save.calls
        assert json.loads(write.request.content) == IsPartialDict({
            "user_id": "alice",
            "tags": ["ops"],
            "files": [],
            "memory_key": "day",
        })

    async def test_inbox_only_then_user_turn_with_tool(self, respx_mock: "respx.MockRouter") -> None:
        search = respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(json={"results": []})
        stream = MemoryStream()
        stream.enqueue("internal note", origin="service")
        tool_call = ToolCallEvent(name="loom_search", arguments='{"query":"release"}', id="call-1")
        inbox = TrackingConfig(TestConfig("noted"))
        config = TrackingConfig(TestConfig(tool_call, "done"))
        async with LoomMemory(org="acme", namespace="support", base_url=_BASE_URL, api_key="test") as memory:
            assistant = Agent(
                "assistant", config=config, tools=[LoomMemoryToolkit(memory)], middleware=[LoomRecallPolicy(memory)]
            )
            await assistant.ask(stream=stream, config=inbox)
            assert not respx_mock.calls
            await assistant.ask("deploy?", stream=stream)
        assert [json.loads(c.request.content)["query"] for c in search.calls] == ["deploy?", "release", "deploy?"]
        [service] = inbox.calls
        assert service.messages == (ModelRequest([TextInput("internal note")]),)
        first, follow_up = config.calls
        assert first.messages == (
            *service.messages,
            ModelResponse(ModelMessage("noted")),
            ModelRequest([TextInput("deploy?")]),
        )
        assert_tool_round(first, follow_up, tool_call, ToolResult(LoomSearchResponse("release", False)))

    async def test_manual_close_without_context_manager(
        self, respx_mock: "respx.MockRouter", context: "Context"
    ) -> None:
        search = respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(json={"results": []})
        memory = LoomMemory(org="acme", namespace="support", base_url=_BASE_URL, api_key="test")
        tool = LoomMemoryToolkit(memory).search()
        policy = LoomRecallPolicy(memory)
        try:
            await invoke(tool, "loom_search", {"query": "deploy?"}, expected=LoomSearchResponse("deploy?", False))
        finally:
            await memory.close()
        with pytest.raises(RuntimeError, match="closed"):
            await invoke(tool, "loom_search", {"query": "deploy?"})
        with pytest.raises(RuntimeError, match="closed"):
            await policy.apply([], [ModelRequest([TextInput("deploy?")])], context)
        assert search.call_count == 1

    async def test_recall_failure_propagates_and_closes_memory(self, respx_mock: "respx.MockRouter") -> None:
        respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(403, json={"message": "denied"})
        memory = LoomMemory(org="acme", namespace="support", base_url=_BASE_URL, api_key="test")
        config = TrackingConfig(TestConfig("unreachable"))
        with pytest.raises(AuthInsufficient):
            async with memory:
                await Agent("assistant", config=config, middleware=[LoomRecallPolicy(memory)]).ask("deploy?")
        assert not config.calls
        with pytest.raises(RuntimeError, match="closed"):
            await invoke(LoomMemoryToolkit(memory), "loom_search", {"query": "again"})

    async def test_cancellation_closes_memory(self, respx_mock: "respx.MockRouter") -> None:
        respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(json={"results": []})
        memory = LoomMemory(org="acme", namespace="support", base_url=_BASE_URL, api_key="test")
        gate = Gate()
        config = TrackingConfig(TestConfig(gate, "done"))
        async with asyncio.TaskGroup() as group:
            task = group.create_task(_run_until_cancelled(memory, config))
            await gate.wait_until_running()
            task.cancel()
        assert task.cancelled() and gate.cancelled
        [call] = config.calls
        assert call.messages == (ModelRequest([TextInput("deploy?")]),)
        await memory.close()
        with pytest.raises(RuntimeError, match="closed"):
            await invoke(LoomMemoryToolkit(memory), "loom_search", {"query": "again"})

    async def test_recall_rejects_borrowed_auto_run(self, respx_mock: "respx.MockRouter") -> None:
        async with LoomAgent(org="acme", namespace="support", base_url=_BASE_URL, api_key="test") as client:
            with pytest.raises(ValueError, match="auto_run"):
                LoomRecallPolicy(LoomMemory(client))
            assert client.auto_run
        assert not respx_mock.calls

    async def test_borrowed_client_stays_open(self, respx_mock: "respx.MockRouter") -> None:
        search = respx_mock.post(f"{_BASE_URL}/v1/memory.search").respond(json={"results": []})
        async with LoomAgent(
            org="acme", namespace="support", base_url=_BASE_URL, api_key="test", auto_run=False
        ) as client:
            async with LoomMemory(client) as memory:
                await invoke(
                    LoomMemoryToolkit(memory),
                    "loom_search",
                    {"query": "first"},
                    expected=LoomSearchResponse("first", False),
                )
            await memory.close()
            await client.memory.search("second")
        assert search.call_count == 2

    @pytest.mark.parametrize("initial", [(), ("first", "second")])
    async def test_skipped_turn_retains_session_protection(
        self, tmp_path: "Path", respx_mock: "respx.MockRouter", initial: tuple[str, ...]
    ) -> None:
        # Unavailable protection state is protected, including on non-POSIX systems.
        root = SessionProtection(base=tmp_path, id="00000000-0000-4000-8000-000000000000")
        config = TrackingConfig(TestConfig("noted"))
        stream = MemoryStream()
        if not initial:
            stream.enqueue("internal note", origin="service")
        async with LoomMemory(org="acme", namespace="support", base_url=_BASE_URL, api_key="test") as memory:
            assistant = Agent("assistant", config=config, middleware=[LoomRecallPolicy(memory)])
            with observation_scope((root,)):
                await assistant.ask(*initial, stream=stream)
            with pytest.raises(AutomaticCaptureSuppressed):
                await assistant.ask("deploy?", stream=stream)
        [call] = config.calls
        assert not call.prompt
        assert not respx_mock.calls

    async def test_protected_session_only_checks_actual_searches(self, context: "Context", tmp_path: "Path") -> None:
        root = SessionProtection(base=tmp_path, id="00000000-0000-4000-8000-000000000000")
        async with LoomAgent(
            org="acme", namespace="support", base_url=_BASE_URL, api_key="test", session_protection=root, auto_run=False
        ) as client:
            policy = LoomRecallPolicy(LoomMemory(client))
            assert await policy.apply([], [], context) == ([], [])
            with pytest.raises(AutomaticCaptureSuppressed):
                await policy.apply([], [ModelRequest([TextInput("deploy?")])], context)
