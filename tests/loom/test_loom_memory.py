# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

import pytest
from ag2 import Agent as Assistant
from ag2 import MemoryStream, Middleware, Variable
from ag2.assembly import AssemblerMiddleware
from ag2.events import ModelMessage, ModelRequest, ModelResponse, TextInput
from ag2.middleware import BaseMiddleware
from ag2.testing import Gate, TestConfig, TrackingConfig
from dirty_equals import IsPartialDict
from loom.agent import Agent
from loom.memory import MemorySearchHit, MemorySearchResult
from loom.sync import SyncAgent

from ag2_extension.loom import (
    LoomMemory,
    LoomMemoryHit,
    LoomMemoryToolkit,
    LoomRecallPolicy,
    LoomSaveResponse,
    LoomSearchResponse,
)
from tests._helpers import run_sdk_cases

from ._helpers import RECALL_HEADER, functions, invoke

if TYPE_CHECKING:
    from ag2 import Context
    from ag2.events import BaseEvent
    from ag2.middleware import AgentTurn

_SEARCH_KWARGS = MappingProxyType({"namespace_scope": "this", "bodies": "full", "explain": False, "auto_touch": False})


class _WaitForInput(BaseMiddleware):
    def __init__(self, event: "BaseEvent", context: "Context", *, gate: Gate) -> None:
        super().__init__(event, context)
        self.gate = gate

    async def on_turn(self, call_next: "AgentTurn", event: "BaseEvent", context: "Context") -> ModelResponse:
        await self.gate.pause()
        return await call_next(event, context)


class _Transport:
    def __init__(self) -> None:
        self.session_protection = None


class _Blocking(SyncAgent):
    def __init__(self) -> None:
        """Skip the real client. The type check only needs the subclass."""


class FakeLoom:
    """Stand-in for ``loom.Agent`` with the two methods the extension calls."""

    def __init__(self) -> None:
        self.auto_run = False
        self.transport = _Transport()
        self.memory = self
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.result = MemorySearchResult([])
        self.saved: dict[str, object] = {"version": 2, "conflict_verdict": "clear", "noop": False}
        self.receipt: object | None = None

    async def search(self, query: str, **kwargs: object) -> MemorySearchResult:
        self.calls.append((query, kwargs))
        return self.result

    async def set(self, memory_key: str, value: object, **kwargs: object) -> object:
        self.calls.append((memory_key, {"value": value, **kwargs}))
        if self.receipt is not None:
            return self.receipt
        return {"memory_key": memory_key, **self.saved}


def _hit(
    key: str,
    content: str,
    *,
    similarity: float = 0.9,
    below: bool = False,
    code_state: str = "",
) -> MemorySearchHit:
    return MemorySearchHit(
        key,
        "semantic",
        content,
        similarity=similarity,
        below_threshold=below,
        code_state=code_state,
    )


def _agent(client: FakeLoom | _Blocking) -> Agent:
    """The stand-ins only implement the calls the extension makes."""
    return cast(Agent, client)


@pytest.fixture
def client() -> FakeLoom:
    return FakeLoom()


@pytest.fixture
def memory(client: FakeLoom) -> LoomMemory:
    return LoomMemory(_agent(client))


def test_sync_agent_is_refused() -> None:
    with pytest.raises(TypeError, match="loom.Agent"):
        LoomMemory(_agent(_Blocking()))


def test_existing_client_cannot_be_combined_with_connection_options(client: FakeLoom) -> None:
    with pytest.raises(ValueError, match="existing agent"):
        LoomMemory(_agent(client), namespace="other")


class TestMemoryOptions:
    @pytest.mark.parametrize("limit", [0, False])
    def test_invalid_top_k_is_rejected(self, memory: LoomMemory, limit: int) -> None:
        with pytest.raises(ValueError, match="top_k"):
            LoomMemory(top_k=limit)
        with pytest.raises(ValueError, match="top_k"):
            LoomRecallPolicy(memory, top_k=limit)

    @pytest.mark.parametrize("uid", ["", "-", " - ", "*", " alice ", "\t"])
    def test_ambiguous_user_is_rejected(self, memory: LoomMemory, uid: str) -> None:
        with pytest.raises(ValueError, match="user_id"):
            LoomMemory(user_id=uid)
        with pytest.raises(ValueError, match="user_id"):
            LoomRecallPolicy(memory, user_id=uid)

    @pytest.mark.parametrize("tags", ["ops", [], [""], ["ops", "  "]])
    def test_invalid_tags_are_rejected(self, tags: str | list[str]) -> None:
        with pytest.raises(ValueError, match="tags"):
            LoomMemory(tags=tags)
        with pytest.raises(ValueError, match="tags"):
            LoomRecallPolicy(LoomMemory(tags=["ops"]), tags=tags)


def test_loom_sdk(tmp_path: Path) -> None:
    run_sdk_cases(tmp_path, Path(__file__).with_name("loom_sdk.py"), env={"LOOM_AUTO_RUN": "1"})


@pytest.mark.asyncio
class TestTools:
    async def test_schema_exposes_query_and_save_fields(self, memory: LoomMemory, context: "Context") -> None:
        toolkit = LoomMemoryToolkit(memory)
        search, save = await functions(toolkit, context)

        assert (search.name, save.name) == ("loom_search", "loom_save")
        assert search.parameters == {
            "type": "object",
            "required": ["query"],
            "properties": {"query": IsPartialDict({"type": "string", "description": "The memory search query."})},
        }
        assert save.parameters == IsPartialDict({
            "type": "object",
            "required": ["memory_key", "value"],
            "properties": IsPartialDict({
                "memory_key": IsPartialDict({"type": "string"}),
                "value": IsPartialDict({"type": "string"}),
                "files": IsPartialDict({
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                }),
            }),
        })

    async def test_search_sends_the_namespace_and_keeps_hits(self, client: FakeLoom) -> None:
        client.result = MemorySearchResult([
            _hit("deploy_window", "Deploys run Tue and Thu.", code_state="fresh"),
            _hit("blank", "  "),
            _hit("weak", "ignore me", below=True),
        ])
        toolkit = LoomMemoryToolkit(LoomMemory(_agent(client), user_id="alice", tags=["ops"], top_k=5))

        await invoke(
            toolkit,
            "loom_search",
            {"query": "when can we deploy?"},
            expected=LoomSearchResponse(
                "when can we deploy?",
                False,
                [LoomMemoryHit("deploy_window", "Deploys run Tue and Thu.", 0.9, "fresh")],
            ),
        )

        assert client.calls == [
            (
                "when can we deploy?",
                {
                    "top_k": 5,
                    "tags": ["ops"],
                    "user_id": "alice",
                    **_SEARCH_KWARGS,
                },
            )
        ]

    async def test_search_preserves_indentation_and_trailing_newlines(
        self, client: FakeLoom, memory: LoomMemory
    ) -> None:
        code = "    return result\n"
        client.result = MemorySearchResult([_hit("code", code), _hit("blank", " \t\n")])
        await invoke(
            LoomMemoryToolkit(memory),
            "loom_search",
            {"query": "example"},
            expected=LoomSearchResponse("example", False, [LoomMemoryHit("code", code, 0.9)]),
        )

    async def test_abstain_returns_no_hits(self, client: FakeLoom, memory: LoomMemory) -> None:
        client.result = MemorySearchResult([_hit("deploy_window", "Tue and Thu.")], abstain=True)
        toolkit = LoomMemoryToolkit(memory)

        await invoke(toolkit, "loom_search", {"query": "deploy"}, expected=LoomSearchResponse("deploy", True))

    @pytest.mark.parametrize("missing", ["user_id", "tags", "top_k", "honour_abstain"])
    async def test_missing_search_variable(self, client: FakeLoom, memory: LoomMemory, missing: str) -> None:
        search = LoomMemoryToolkit(memory).search(
            user_id=Variable("user_id"),
            tags=Variable("tags"),
            top_k=Variable("top_k"),
            honour_abstain=Variable("honour_abstain"),
        )
        variables = {"user_id": "alice", "tags": ["ops"], "top_k": 2, "honour_abstain": True}
        del variables[missing]
        with pytest.raises(KeyError, match=missing):
            await invoke(search, "loom_search", {"query": "deploy"}, variables=variables)
        assert client.calls == []

    @pytest.mark.parametrize("missing", ["uid", "tags"])
    async def test_missing_save_variable(self, client: FakeLoom, memory: LoomMemory, missing: str) -> None:
        save = LoomMemoryToolkit(memory).save(user_id=Variable("uid"), tags=Variable("tags"))
        variables = {"uid": "alice", "tags": ["ops"]}
        del variables[missing]
        with pytest.raises(KeyError, match=missing):
            await invoke(save, "loom_save", {"memory_key": "day", "value": "Tuesday"}, variables=variables)
        assert client.calls == []

    @pytest.mark.parametrize("variables", [{"uid": "-"}, {"uid": " alice "}, {"tags": [""]}, {"tags": []}])
    async def test_invalid_variable_never_reaches_loom(self, client: FakeLoom, variables: dict[str, object]) -> None:
        toolkit = LoomMemoryToolkit(LoomMemory(_agent(client), user_id="alice", tags=["ops"]))
        scope = {"uid": "alice", "tags": ["ops"], **variables}
        search = toolkit.search(user_id=Variable("uid"), tags=Variable("tags"))
        save = toolkit.save(user_id=Variable("uid"), tags=Variable("tags"))
        with pytest.raises(ValueError, match="user_id|tags"):
            await invoke(search, "loom_search", {"query": "deploy"}, variables=scope)
        with pytest.raises(ValueError, match="user_id|tags"):
            await invoke(save, "loom_save", {"memory_key": "day", "value": "Tuesday"}, variables=scope)
        assert client.calls == []

    @pytest.mark.parametrize("param", ["top_k", "honour_abstain"])
    async def test_null_search_setting_is_not_a_valid_override(
        self, client: FakeLoom, memory: LoomMemory, param: str
    ) -> None:
        search = LoomMemoryToolkit(memory).search(top_k=Variable("top_k"), honour_abstain=Variable("honour_abstain"))
        with pytest.raises(ValueError, match=param):
            await invoke(
                search, "loom_search", {"query": "deploy"}, variables={"top_k": 2, "honour_abstain": True, param: None}
            )
        assert client.calls == []

    async def test_dynamic_search_options(self, client: FakeLoom, memory: LoomMemory) -> None:
        client.result = MemorySearchResult([_hit("weak", "Tuesday", similarity=0.1, below=True)], abstain=True)
        search = LoomMemoryToolkit(memory).search(
            user_id=Variable("uid"), tags=Variable("tags"), top_k=Variable("k"), honour_abstain=Variable("strict")
        )
        await invoke(
            search,
            "loom_search",
            {"query": "deploy"},
            expected=LoomSearchResponse("deploy", True, [LoomMemoryHit("weak", "Tuesday", 0.1)]),
            variables={"uid": "alice", "tags": ["ops"], "k": 501, "strict": False},
        )
        assert client.calls == [("deploy", {**_SEARCH_KWARGS, "user_id": "alice", "tags": ["ops"], "top_k": 500})]

    @pytest.mark.parametrize(
        ("variables", "expected"),
        [
            ({"uid": None, "tags": None}, {"user_id": "alice", "tags": ["ops"]}),
            ({"uid": "bob", "tags": ["dev"]}, {"user_id": "bob", "tags": ["dev"]}),
        ],
    )
    async def test_variable_scope_for_both_tools(
        self, client: FakeLoom, variables: dict[str, object], expected: dict[str, object]
    ) -> None:
        toolkit = LoomMemoryToolkit(LoomMemory(_agent(client), user_id="alice", tags=["ops"]))
        search = toolkit.search(user_id=Variable("uid"), tags=Variable("tags"))
        save = toolkit.save(user_id=Variable("uid"), tags=Variable("tags"))
        await invoke(
            search,
            "loom_search",
            {"query": "deploy"},
            expected=LoomSearchResponse("deploy", False),
            variables=variables,
        )
        await invoke(
            save,
            "loom_save",
            {"memory_key": "day", "value": "Tuesday"},
            expected=LoomSaveResponse("day", version=2, conflict_verdict="clear"),
            variables=variables,
        )
        assert client.calls == [
            ("deploy", {**_SEARCH_KWARGS, **expected, "top_k": 5}),
            ("day", {**expected, "value": "Tuesday", "files": None}),
        ]

    async def test_null_user_variable_cannot_drop_user_filter(self, client: FakeLoom, memory: LoomMemory) -> None:
        tool = LoomMemoryToolkit(memory).search(user_id=Variable("uid"))
        with pytest.raises(ValueError, match="user_id"):
            await invoke(tool, "loom_search", {"query": "deploy"}, variables={"uid": None})
        assert client.calls == []

    async def test_save_forwards_key_text_and_files(self, client: FakeLoom) -> None:
        client.saved = {"version": 4, "conflict_verdict": "clear", "noop": False, "coalesced": True}
        toolkit = LoomMemoryToolkit(LoomMemory(_agent(client), user_id="alice", tags=["ops"]))

        await invoke(
            toolkit,
            "loom_save",
            {"memory_key": "deploy_window", "value": "Tue and Thu only.", "files": ["docs/deploy.md"]},
            expected=LoomSaveResponse("deploy_window", version=4, coalesced=True, conflict_verdict="clear"),
        )

        assert client.calls == [
            (
                "deploy_window",
                {
                    "value": "Tue and Thu only.",
                    "tags": ["ops"],
                    "user_id": "alice",
                    "files": ["docs/deploy.md"],
                },
            )
        ]

    async def test_non_object_save_receipt_is_refused(self, client: FakeLoom, memory: LoomMemory) -> None:
        client.receipt = ["nope"]

        with pytest.raises(TypeError, match="non-object"):
            await invoke(LoomMemoryToolkit(memory), "loom_save", {"memory_key": "k", "value": "v"})


@pytest.mark.asyncio
class TestRecall:
    async def test_latest_user_message_is_added_to_the_prompt(self, client: FakeLoom, context: "Context") -> None:
        client.result = MemorySearchResult([_hit("deploy_window", "Deploys run Tue and Thu.")])
        memory = LoomMemory(_agent(client), user_id="alice", top_k=3)
        policy = LoomRecallPolicy(memory)
        events: list[BaseEvent] = [
            ModelRequest([TextInput("older question")]),
            ModelRequest([TextInput("system note")], origin="service"),
            ModelRequest([TextInput("When is the deploy window?")]),
        ]

        expected_events = [event.to_dict() for event in events]
        prompts, returned = await policy.apply(["You are helpful."], events, context)

        assert [event.to_dict() for event in returned] == expected_events
        assert prompts == ["You are helpful.", RECALL_HEADER + '"Deploys run Tue and Thu."']
        assert client.calls == [
            (
                "When is the deploy window?",
                {
                    "top_k": 3,
                    "tags": None,
                    "user_id": "alice",
                    **_SEARCH_KWARGS,
                },
            )
        ]

    async def test_policy_overrides_do_not_change_tool_defaults(self, client: FakeLoom, context: "Context") -> None:
        memory = LoomMemory(_agent(client), user_id="alice", tags=["ops"], top_k=5)
        policy = LoomRecallPolicy(memory, top_k=2)
        await policy.apply([], [ModelRequest([TextInput("deploy?")])], context)
        await invoke(
            LoomMemoryToolkit(memory),
            "loom_search",
            {"query": "deploy?"},
            expected=LoomSearchResponse("deploy?", False),
        )

        shared = {**_SEARCH_KWARGS, "user_id": "alice", "tags": ["ops"]}
        assert client.calls == [("deploy?", {**shared, "top_k": 2}), ("deploy?", {**shared, "top_k": 5})]

    @pytest.mark.parametrize("direct", [True, False])
    async def test_recall_works_without_tools(self, client: FakeLoom, memory: LoomMemory, direct: bool) -> None:
        client.result = MemorySearchResult([_hit("day", "Tuesday")])
        config = TrackingConfig(TestConfig("done"))
        policy = LoomRecallPolicy(memory)
        middleware = policy if direct else Middleware(AssemblerMiddleware, policies=[policy])
        assistant = Assistant("assistant", config=config, middleware=[middleware])
        await assistant.ask("deploy?")
        [call] = config.calls
        assert call.messages == (ModelRequest([TextInput("deploy?")]),)
        assert not call.tools
        assert call.prompt == (RECALL_HEADER + '"Tuesday"',)

    @pytest.mark.parametrize("messages", [(), ("deploy?",)])
    async def test_merged_service_input_is_not_sent_to_loom(
        self, client: FakeLoom, memory: LoomMemory, messages: tuple[str, ...]
    ) -> None:
        stream = MemoryStream()
        stream.enqueue("internal note", origin="service")
        policy = LoomRecallPolicy(memory)
        config = TrackingConfig(TestConfig("done"))
        assistant = Assistant("assistant", config=config, middleware=[policy])
        await assistant.ask(*messages, stream=stream)
        assert client.calls == []
        [call] = config.calls
        assert call.messages == (ModelRequest([TextInput("internal note"), *(TextInput(m) for m in messages)]),)
        assert not call.prompt

    async def test_inbox_only_replay_preserves_service_origin(self, client: FakeLoom, memory: LoomMemory) -> None:
        stream = MemoryStream()
        stream.enqueue("internal note", origin="service")
        config = TrackingConfig(TestConfig("noted"))
        assistant = Assistant("assistant", config=config, middleware=[LoomRecallPolicy(memory)])
        await assistant.ask(stream=stream)
        request, _ = await stream.history.get_events()
        assert isinstance(request, ModelRequest)

        restored = Assistant("restored", config=config, middleware=[LoomRecallPolicy(memory)])
        await restored.resume(request)

        assert client.calls == []
        assert request.origin == "service"
        original, replay = config.calls
        assert original.messages == replay.messages == (ModelRequest([TextInput("internal note")]),)

    @pytest.mark.parametrize("initial", [(), ("first", "second")])
    async def test_later_user_input_enables_recall_after_skipped_request(
        self, client: FakeLoom, memory: LoomMemory, initial: tuple[str, ...]
    ) -> None:
        client.result = MemorySearchResult([_hit("day", "Tuesday")])
        gate = Gate()
        config = TrackingConfig(TestConfig(gate, "noted", "done"))
        assistant = Assistant("assistant", config=config, middleware=[LoomRecallPolicy(memory)])
        async with assistant.run(*initial) as run:
            run.start()
            await gate.wait_until_running()
            run.enqueue("deploy?")
            gate.release()
            await run.result()

        first, second = config.calls
        assert not first.prompt
        assert second.messages == (
            *first.messages,
            ModelResponse(ModelMessage("noted")),
            ModelRequest([TextInput("deploy?")]),
        )
        assert second.prompt == (RECALL_HEADER + '"Tuesday"',)
        assert [query for query, _ in client.calls] == ["deploy?"]

    async def test_user_queued_before_first_call_is_not_service_input(
        self, client: FakeLoom, memory: LoomMemory
    ) -> None:
        config = TrackingConfig(TestConfig("done"))
        assistant = Assistant("assistant", config=config, middleware=[LoomRecallPolicy(memory)])
        async with assistant.run() as run:
            run.enqueue("deploy?")
            await run.result()
        [call] = config.calls
        assert call.messages == (ModelRequest([TextInput("deploy?")]),)
        assert [query for query, _ in client.calls] == ["deploy?"]

    async def test_user_queued_while_earlier_middleware_waits(self, client: FakeLoom, memory: LoomMemory) -> None:
        gate = Gate()
        wait = Middleware(_WaitForInput, gate=gate)
        stream = MemoryStream()
        assistant = Assistant("assistant", config=TestConfig("done"), middleware=[wait, LoomRecallPolicy(memory)])
        async with assistant.run(stream=stream) as run:
            run.start()
            await gate.wait_until_running()
            run.enqueue("deploy?")
            gate.release()
            await run.result()

        request, _ = await stream.history.get_events()
        assert isinstance(request, ModelRequest)
        assert request.origin == "user"
        assert [query for query, _ in client.calls] == ["deploy?"]

    async def test_recall_budgets_whole_hits_including_whitespace(
        self, client: FakeLoom, memory: LoomMemory, context: "Context"
    ) -> None:
        first_line = RECALL_HEADER + r'"    return result\n"'
        exact_fit = "x" * (8192 - len(first_line) - len('\n""'))
        client.result = MemorySearchResult([
            _hit("padded", " " * 8192 + "Tuesday"),
            _hit("blank", " \t\n"),
            _hit("code", "    return result\n"),
            _hit("too_long", "y" * len(exact_fit) + " "),
            _hit("fits", exact_fit),
        ])
        prompts, _ = await LoomRecallPolicy(memory).apply([], [ModelRequest([TextInput("example")])], context)
        assert prompts == [f'{first_line}\n"{exact_fit}"']

    async def test_recall_quotes_untrusted_text_and_skips_oversized_hits(
        self, client: FakeLoom, memory: LoomMemory, context: "Context"
    ) -> None:
        content = 'Tuesday.\n\n## Another heading\n"quoted"\u0085next\u2028line\u2029paragraph'
        client.result = MemorySearchResult([_hit("large", "x" * 8192), _hit("note", content)])
        policy = LoomRecallPolicy(memory)
        prompts, _ = await policy.apply([], [ModelRequest([TextInput("deploy?")])], context)
        expected = r'"Tuesday.\n\n## Another heading\n\"quoted\"\u0085next\u2028line\u2029paragraph"'
        assert prompts == [RECALL_HEADER + expected]

    async def test_abstain_and_inbox_messages_do_not_add_a_block(
        self, client: FakeLoom, memory: LoomMemory, context: "Context"
    ) -> None:
        client.result = MemorySearchResult([_hit("deploy_window", "Tue and Thu.")], abstain=True)
        policy = LoomRecallPolicy(memory)
        user_turn: list[BaseEvent] = [ModelRequest([TextInput("deploy?")])]
        inbox: list[BaseEvent] = [ModelRequest([TextInput("inbox")], origin="service", starts_turn=False)]

        abstained, _ = await policy.apply([], user_turn, context)
        skipped, _ = await policy.apply([], inbox, context)
        continued, _ = await policy.apply([], [*user_turn, *inbox], context)

        assert abstained == []
        assert skipped == []
        assert continued == []
        assert len(client.calls) == 1
