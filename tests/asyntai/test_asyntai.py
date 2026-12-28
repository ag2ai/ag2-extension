# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import json
from typing import Any

import httpx
import pytest
from ag2 import Agent, Context, DataInput, MemoryStream, Variable
from ag2.events import ModelResponse, ToolCallEvent, ToolCallsEvent, ToolResultsEvent
from ag2.testing import TestConfig, TrackingConfig
from ag2.tools.final.function_tool import FunctionToolSchema
from ag2.tools.tool import Tool
from dirty_equals import IsPartialDict

from ag2_extensions.asyntai import (
    AsyntaiAnswer,
    AsyntaiConversation,
    AsyntaiKnowledgeAdded,
    AsyntaiKnowledgeEntries,
    AsyntaiLeads,
    AsyntaiToolkit,
    AsyntaiWebsites,
)

BASE_URL = "https://asyntai.com/api/v1"
API_KEY = "test-key"  # pragma: allowlist secret

ANSWER = {"success": True, "response": "Shipping costs 19 euros.", "session_id": "api_abc"}
WEBSITES = {"success": True, "websites": [{"id": 12, "domain": "example.com"}, "not-a-website"]}
ADDED_TEXT = {"success": True, "id": "6624c7b8-f270-4996-b5f1-7ddb114db0bf", "title": "Shipping", "chunks_created": 2}
ADDED_URL = {
    "success": True,
    "id": "72140d97-2e52-4e95-9044-374833e8a9c5",
    "title": "Home",
    "url": "https://example.com/",
    "chunks_created": 3,
}
ENTRIES = {"success": True, "entries": [{"id": "6624c7b8-f270-4996-b5f1-7ddb114db0bf", "title": "Shipping"}]}
LEADS = {"success": True, "leads": [{"email": "ann@example.com", "session_id": "s1"}]}
MESSAGES = {"success": True, "messages": [{"role": "user", "content": "Hi"}]}


class MockAPI:
    """Answers the toolkit's requests from canned responses and records them."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._responses: dict[tuple[str, str], httpx.Response] = {}

    def respond(self, method: str, path: str, response: httpx.Response) -> None:
        self._responses[method, f"{BASE_URL}{path}"] = response

    @property
    def last_request(self) -> httpx.Request:
        return self.requests[-1]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responses[request.method, str(request.url.copy_with(query=None))]


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> MockAPI:
    stub = MockAPI()
    real_client = httpx.AsyncClient

    def make_client(**kwargs: Any) -> httpx.AsyncClient:
        kwargs.pop("proxy")
        return real_client(**kwargs, transport=httpx.MockTransport(stub.handle))

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    return stub


@pytest.fixture
def context() -> Context:
    return Context(stream=MemoryStream())


@pytest.fixture(autouse=True)
def _no_ambient_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASYNTAI_API_KEY", raising=False)


def _config(tool_name: str, arguments: dict[str, object]) -> TestConfig:
    return TestConfig(
        ModelResponse(
            tool_calls=ToolCallsEvent([ToolCallEvent(arguments=json.dumps(arguments), name=tool_name)]),
        ),
        "done",
    )


async def _run_event(
    tools: Tool, tool_name: str, arguments: dict[str, object], variables: dict[str, object] | None = None
) -> ToolResultsEvent:
    """Run one tool call through a real agent and return the tool results event."""
    config = TrackingConfig(_config(tool_name, arguments))
    agent = Agent("a", config=config, tools=[tools])
    await agent.ask("go", variables=variables or {})
    event = config.mock.call_args_list[1].args[0]
    assert isinstance(event, ToolResultsEvent)
    return event


async def _run_tool(
    tools: Tool, tool_name: str, arguments: dict[str, object], variables: dict[str, object] | None = None
) -> object:
    """Run one tool call through a real agent and return the tool's result part."""
    event = await _run_event(tools, tool_name, arguments, variables)
    return event.results[0].result.parts[0]


class TestConstructor:
    def test_requires_api_key(self) -> None:
        with pytest.raises(ValueError, match="ASYNTAI_API_KEY"):
            AsyntaiToolkit()

    def test_reads_key_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ASYNTAI_API_KEY", "from-env")
        assert AsyntaiToolkit()._api_key == "from-env"

    def test_argument_beats_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ASYNTAI_API_KEY", "from-env")
        assert AsyntaiToolkit(api_key="explicit")._api_key == "explicit"

    def test_strips_trailing_slash(self) -> None:
        assert AsyntaiToolkit(API_KEY, base_url="https://x.test/api/v1/")._base_url == "https://x.test/api/v1"


@pytest.mark.asyncio
class TestSchema:
    async def test_default_tools_are_read_only(self, context: Context) -> None:
        schemas = list(await AsyntaiToolkit(API_KEY).schemas(context))

        assert [s.function.name for s in schemas if isinstance(s, FunctionToolSchema)] == [
            "asyntai_ask_website",
            "asyntai_list_websites",
        ]

    async def test_all_tools(self, context: Context) -> None:
        schemas = list(await AsyntaiToolkit(API_KEY, all_tools=True).schemas(context))

        assert [s.function.name for s in schemas if isinstance(s, FunctionToolSchema)] == [
            "asyntai_ask_website",
            "asyntai_list_websites",
            "asyntai_add_text",
            "asyntai_add_url",
            "asyntai_list_knowledge",
            "asyntai_get_leads",
            "asyntai_get_conversation",
        ]

    async def test_ask_schema_hides_context(self, context: Context) -> None:
        [schema] = list(await AsyntaiToolkit(API_KEY).ask().schemas(context))

        assert isinstance(schema, FunctionToolSchema)
        assert schema.function.parameters == IsPartialDict({
            "required": ["question"],
            "properties": IsPartialDict({"question": IsPartialDict({"type": "string"})}),
        })
        assert "ctx" not in schema.function.parameters["properties"]

    async def test_custom_name_and_description(self, context: Context) -> None:
        custom = AsyntaiToolkit(API_KEY).ask(name="ask_docs", description="Ask our docs.")

        [schema] = list(await custom.schemas(context))

        assert schema.function.name == "ask_docs"
        assert schema.function.description == "Ask our docs."


@pytest.mark.asyncio
class TestAsk:
    async def test_returns_answer(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))

        part = await _run_tool(AsyntaiToolkit(API_KEY), "asyntai_ask_website", {"question": "Shipping?"})

        assert part == DataInput(AsyntaiAnswer(answer="Shipping costs 19 euros.", session_id="api_abc"))
        assert json.loads(api.last_request.content) == {"message": "Shipping?"}

    async def test_sends_bearer_key(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))

        await _run_tool(AsyntaiToolkit(API_KEY), "asyntai_ask_website", {"question": "Q"})

        assert api.last_request.headers["Authorization"] == f"Bearer {API_KEY}"

    async def test_sends_session_id(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))

        await _run_tool(AsyntaiToolkit(API_KEY), "asyntai_ask_website", {"question": "Q", "session_id": "api_abc"})

        assert json.loads(api.last_request.content)["session_id"] == "api_abc"

    async def test_toolkit_website_is_the_default(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))

        await _run_tool(AsyntaiToolkit(API_KEY, website_id=12), "asyntai_ask_website", {"question": "Q"})

        assert json.loads(api.last_request.content)["website_id"] == 12

    async def test_model_website_beats_the_default(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))

        await _run_tool(AsyntaiToolkit(API_KEY, website_id=12), "asyntai_ask_website", {"question": "Q", "website": 34})

        assert json.loads(api.last_request.content)["website_id"] == 34

    async def test_website_from_variable(self, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(200, json=ANSWER))
        toolkit = AsyntaiToolkit(API_KEY, website_id=Variable("site"))

        await _run_tool(toolkit, "asyntai_ask_website", {"question": "Q"}, variables={"site": 56})

        assert json.loads(api.last_request.content)["website_id"] == 56


@pytest.mark.asyncio
class TestOtherTools:
    async def test_list_websites_skips_bad_items(self, api: MockAPI) -> None:
        api.respond("GET", "/websites/", httpx.Response(200, json=WEBSITES))

        part = await _run_tool(AsyntaiToolkit(API_KEY), "asyntai_list_websites", {})

        assert part == DataInput(AsyntaiWebsites(websites=[{"id": 12, "domain": "example.com"}]))

    async def test_add_text(self, api: MockAPI) -> None:
        api.respond("POST", "/knowledge/text/", httpx.Response(200, json=ADDED_TEXT))

        part = await _run_tool(
            AsyntaiToolkit(API_KEY, all_tools=True, website_id=12),
            "asyntai_add_text",
            {"title": "Shipping", "content": "Shipping costs 19 euros."},
        )

        assert part == DataInput(
            AsyntaiKnowledgeAdded(entry_id="6624c7b8-f270-4996-b5f1-7ddb114db0bf", title="Shipping", chunks_created=2)
        )
        assert json.loads(api.last_request.content) == {
            "title": "Shipping",
            "content": "Shipping costs 19 euros.",
            "website_id": 12,
        }

    async def test_add_url(self, api: MockAPI) -> None:
        api.respond("POST", "/knowledge/url/", httpx.Response(200, json=ADDED_URL))

        part = await _run_tool(AsyntaiToolkit(API_KEY).add_url(), "asyntai_add_url", {"url": "https://example.com/"})

        assert part == DataInput(
            AsyntaiKnowledgeAdded(
                entry_id="72140d97-2e52-4e95-9044-374833e8a9c5",
                title="Home",
                url="https://example.com/",
                chunks_created=3,
            )
        )
        assert json.loads(api.last_request.content) == {"url": "https://example.com/"}

    async def test_list_knowledge(self, api: MockAPI) -> None:
        api.respond("GET", "/knowledge/", httpx.Response(200, json=ENTRIES))

        part = await _run_tool(AsyntaiToolkit(API_KEY).list_knowledge(), "asyntai_list_knowledge", {"limit": 5})

        assert part == DataInput(
            AsyntaiKnowledgeEntries(entries=[{"id": "6624c7b8-f270-4996-b5f1-7ddb114db0bf", "title": "Shipping"}])
        )
        assert api.last_request.url.params["limit"] == "5"

    async def test_get_leads_drops_empty_filters(self, api: MockAPI) -> None:
        api.respond("GET", "/leads/", httpx.Response(200, json=LEADS))

        part = await _run_tool(AsyntaiToolkit(API_KEY).get_leads(), "asyntai_get_leads", {"since": "2026-01-31"})

        assert part == DataInput(AsyntaiLeads(leads=[{"email": "ann@example.com", "session_id": "s1"}]))
        params = api.last_request.url.params
        assert params["since"] == "2026-01-31"
        assert "email" not in params
        assert "website_id" not in params

    async def test_get_conversation(self, api: MockAPI) -> None:
        api.respond("GET", "/conversations/", httpx.Response(200, json=MESSAGES))

        part = await _run_tool(
            AsyntaiToolkit(API_KEY).get_conversation(), "asyntai_get_conversation", {"session_id": "s1"}
        )

        assert part == DataInput(AsyntaiConversation(session_id="s1", messages=[{"role": "user", "content": "Hi"}]))
        assert api.last_request.url.params["session_id"] == "s1"


@pytest.mark.asyncio
class TestErrors:
    @pytest.mark.parametrize(
        ("status", "error"),
        [(401, "Invalid API key"), (403, "API access requires a paid plan"), (429, "Message limit reached")],
    )
    async def test_error_carries_asyntai_message(self, status: int, error: str, api: MockAPI) -> None:
        api.respond("POST", "/chat/", httpx.Response(status, json={"success": False, "error": error}))
        config = _config("asyntai_ask_website", {"question": "Q"})
        agent = Agent("a", config=config, tools=[AsyntaiToolkit(API_KEY)])

        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await agent.ask("go")

        assert str(exc_info.value) == f"Asyntai API returned HTTP {status}: {error}"
        assert API_KEY not in str(exc_info.value.request.url)

    async def test_non_json_error_reports_the_status(self, api: MockAPI) -> None:
        api.respond("GET", "/websites/", httpx.Response(502, text="<html>Bad gateway</html>"))
        config = _config("asyntai_list_websites", {})
        agent = Agent("a", config=config, tools=[AsyntaiToolkit(API_KEY)])

        with pytest.raises(httpx.HTTPStatusError, match=r"HTTP 502$"):
            await agent.ask("go")

    async def test_non_object_success_body_gives_empty_result(self, api: MockAPI) -> None:
        api.respond("GET", "/websites/", httpx.Response(200, json=["unexpected"]))

        part = await _run_tool(AsyntaiToolkit(API_KEY), "asyntai_list_websites", {})

        assert part == DataInput(AsyntaiWebsites(websites=[]))
