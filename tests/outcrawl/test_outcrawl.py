# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from ag2 import Agent, Context, DataInput, MemoryStream, Variable
from ag2.events import ModelResponse, ToolCallEvent, ToolCallsEvent, ToolResultsEvent
from ag2.testing import TestConfig, TrackingConfig
from ag2.tools.final.function_tool import FunctionToolSchema
from dirty_equals import IsPartialDict

from ag2_extensions.outcrawl import (
    OutcrawlAPIError,
    OutcrawlScrapeResult,
    OutcrawlSearchResponse,
    OutcrawlSearchResult,
    OutcrawlToolkit,
)
from ag2_extensions.outcrawl.toolkit import OutcrawlToolkit as ToolkitImpl

OUTCRAWL_SEARCH_URL = "https://api.outcrawl.ai/v1/search"
OUTCRAWL_SCRAPE_URL = "https://api.outcrawl.ai/v1/scrape"

SAMPLE_SEARCH_RAW: dict[str, Any] = {
    "hits": [
        {"url": "https://ag2.ai", "title": "AG2 Framework", "snippet": "AG2 is an agent framework.", "rank": 1},
        {"url": "https://github.com/ag2ai/ag2", "title": "GitHub - AG2", "snippet": "Open source repo.", "rank": 2},
    ],
    "usage": {"credits": "1"},
}

SAMPLE_SEARCH_SCRAPED_RAW: dict[str, Any] = {
    "hits": [
        {
            "url": "https://ag2.ai",
            "title": "AG2 Framework",
            "snippet": "AG2 is an agent framework.",
            "rank": 1,
            "markdown": "# AG2\nFull page",
        }
    ],
    "usage": {"credits": "2"},
}

SAMPLE_SCRAPE_RAW: dict[str, Any] = {
    "url": "https://ag2.ai/",
    "statusCode": 200,
    "markdown": "# AG2\nFull text",
    "html": "<h1>AG2</h1>",
    "links": ["https://github.com/ag2ai/ag2"],
    "metadata": {"title": "AG2", "description": "Agent framework", "language": "en"},
    "usage": {"credits": "1"},
}


@dataclass
class _MockRoute:
    expected_url: str
    response: httpx.Response
    requests: list[httpx.Request] = field(default_factory=list)

    @property
    def called(self) -> bool:
        return bool(self.requests)

    @property
    def last_request(self) -> httpx.Request:
        return self.requests[-1]


MockPost = Callable[[str, httpx.Response], _MockRoute]


@pytest.fixture
def context() -> Context:
    return Context(stream=MemoryStream())


@pytest.fixture
def mock_post(monkeypatch: pytest.MonkeyPatch) -> MockPost:
    real_async_client = httpx.AsyncClient

    def _register(url: str, response: httpx.Response) -> _MockRoute:
        route = _MockRoute(expected_url=url, response=response)

        def _handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert str(request.url) == route.expected_url
            route.requests.append(request)
            return route.response

        transport = httpx.MockTransport(_handler)

        def _make_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
            kwargs.setdefault("transport", transport)
            return real_async_client(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", _make_client)
        return route

    return _register


def _tool_call_config(
    arguments: dict[str, Any],
    *,
    tool_name: str,
    final_reply: str = "done",
) -> TestConfig:
    return TestConfig(
        ModelResponse(tool_calls=ToolCallsEvent([ToolCallEvent(arguments=json.dumps(arguments), name=tool_name)])),
        final_reply,
    )


def _request_body(route: _MockRoute) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(route.last_request.content)
    return body


def _function_schemas(schemas: Iterable[Any]) -> list[FunctionToolSchema]:
    result: list[FunctionToolSchema] = []
    for schema in schemas:
        assert isinstance(schema, FunctionToolSchema)
        result.append(schema)
    return result


def _first_data(config: TrackingConfig) -> Any:
    tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
    part = tool_results_event.results[0].result.parts[0]
    assert isinstance(part, DataInput)
    return part.data


def test_exported_from_package() -> None:
    assert OutcrawlToolkit is ToolkitImpl


@pytest.mark.asyncio
class TestSchema:
    async def test_default_schemas(self, context: Context) -> None:
        toolkit = OutcrawlToolkit(api_key="test")

        schemas = _function_schemas(await toolkit.schemas(context))

        names = [s.function.name for s in schemas]
        assert names == ["outcrawl_search", "outcrawl_scrape"]

    async def test_search_schema_has_query_param(self, context: Context) -> None:
        toolkit = OutcrawlToolkit(api_key="test")

        schemas = _function_schemas(await toolkit.schemas(context))
        search_schema = next(s for s in schemas if s.function.name == "outcrawl_search")

        assert search_schema.function.parameters == IsPartialDict({
            "required": ["query"],
            "properties": IsPartialDict({"query": IsPartialDict({"type": "string"})}),
        })

    async def test_scrape_schema_has_url_param(self, context: Context) -> None:
        toolkit = OutcrawlToolkit(api_key="test")

        schemas = _function_schemas(await toolkit.schemas(context))
        scrape_schema = next(s for s in schemas if s.function.name == "outcrawl_scrape")

        assert scrape_schema.function.parameters == IsPartialDict({
            "required": ["url"],
            "properties": IsPartialDict({"url": IsPartialDict({"type": "string"})}),
        })

    async def test_custom_tool_name_and_description(self, context: Context) -> None:
        toolkit = OutcrawlToolkit(api_key="test")
        custom = toolkit.search(name="web_search", description="Custom Outcrawl search.")

        [schema] = list(await custom.schemas(context))

        assert schema.function.name == "web_search"
        assert schema.function.description == "Custom Outcrawl search."

    async def test_toolkit_builds_without_api_key(self, monkeypatch: pytest.MonkeyPatch, context: Context) -> None:
        monkeypatch.delenv("OUTCRAWL_API_KEY", raising=False)

        toolkit = OutcrawlToolkit()

        assert len(list(await toolkit.schemas(context))) == 2


@pytest.mark.asyncio
class TestSearchExecution:
    async def test_returns_structured_results(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "AG2 framework"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit])

        await agent.ask("search")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlSearchResponse(
                query="AG2 framework",
                results=[
                    OutcrawlSearchResult(
                        url="https://ag2.ai",
                        title="AG2 Framework",
                        snippet="AG2 is an agent framework.",
                        rank=1,
                    ),
                    OutcrawlSearchResult(
                        url="https://github.com/ag2ai/ag2",
                        title="GitHub - AG2",
                        snippet="Open source repo.",
                        rank=2,
                    ),
                ],
            )
        )

    async def test_sends_bearer_key_and_user_agent(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        headers = route.last_request.headers
        assert headers["authorization"] == "Bearer test"
        assert headers["user-agent"] == "ag2-outcrawl-extension"

    async def test_default_request_sends_only_query(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        assert _request_body(route) == {"query": "q"}

    async def test_scrape_results_returns_page_markdown(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_SCRAPED_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "AG2"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit.search(limit=3, scrape_results=True)])
        await agent.ask("search")

        assert _request_body(route) == {"query": "AG2", "limit": 3, "scrape": True, "formats": ["markdown"]}

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlSearchResponse(
                query="AG2",
                results=[
                    OutcrawlSearchResult(
                        url="https://ag2.ai",
                        title="AG2 Framework",
                        snippet="AG2 is an agent framework.",
                        rank=1,
                        markdown="# AG2\nFull page",
                    )
                ],
            )
        )

    async def test_scrape_results_false_sends_no_scrape(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a",
            config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"),
            tools=[toolkit.search(scrape_results=False)],
        )
        await agent.ask("search")

        assert not {"scrape", "formats"} & _request_body(route).keys()

    async def test_toolkit_level_search_defaults_applied(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_SCRAPED_RAW))
        toolkit = OutcrawlToolkit(api_key="test", limit=2, scrape_results=True)

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        assert _request_body(route) == IsPartialDict({"limit": 2, "scrape": True})

    async def test_missing_rank_falls_back_to_position(self, mock_post: MockPost) -> None:
        raw = {"hits": [{"url": "https://a.io"}, {"url": "https://b.io", "title": "B"}, "not-a-hit"]}
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=raw))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "q"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("search")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlSearchResponse(
                query="q",
                results=[
                    OutcrawlSearchResult(url="https://a.io", rank=1),
                    OutcrawlSearchResult(url="https://b.io", title="B", rank=2),
                ],
            )
        )

    async def test_empty_response_returns_no_results(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=[]))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "q"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("search")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(OutcrawlSearchResponse(query="q"))

    async def test_explicit_base_url(self, mock_post: MockPost) -> None:
        route = mock_post("https://example.test/v1/search", httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test", base_url="https://example.test/")

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        assert route.called

    async def test_timeout_forwarded(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test", timeout=7.5)

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        assert route.last_request.extensions["timeout"]["read"] == 7.5

    async def test_api_error_surfaces(self, mock_post: MockPost) -> None:
        mock_post(
            OUTCRAWL_SEARCH_URL,
            httpx.Response(402, json={"code": "payment_required", "message": "Out of credits"}),
        )
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])

        with pytest.raises(OutcrawlAPIError, match=r"402 \(payment_required\): Out of credits") as exc_info:
            await agent.ask("search")
        assert exc_info.value.status_code == 402
        assert exc_info.value.code == "payment_required"

    async def test_api_error_without_json_body(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(502, text="Bad Gateway"))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])

        with pytest.raises(OutcrawlAPIError, match="Outcrawl API error 502: Bad Gateway") as exc_info:
            await agent.ask("search")
        assert exc_info.value.code is None

    async def test_api_key_read_from_env(self, monkeypatch: pytest.MonkeyPatch, mock_post: MockPost) -> None:
        monkeypatch.setenv("OUTCRAWL_API_KEY", "env-key")
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit()

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])
        await agent.ask("search")

        assert route.last_request.headers["authorization"] == "Bearer env-key"

    async def test_missing_api_key_raises_before_request(
        self, monkeypatch: pytest.MonkeyPatch, mock_post: MockPost
    ) -> None:
        monkeypatch.delenv("OUTCRAWL_API_KEY", raising=False)
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit()

        agent = Agent("a", config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"), tools=[toolkit])

        with pytest.raises(ValueError, match="OUTCRAWL_API_KEY"):
            await agent.ask("search")
        assert not route.called


@pytest.mark.asyncio
class TestScrapeExecution:
    async def test_returns_markdown(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("scrape")

        assert _request_body(route) == {"url": "https://ag2.ai", "formats": ["markdown"]}

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlScrapeResult(
                url="https://ag2.ai/",
                title="AG2",
                description="Agent framework",
                language="en",
                status_code=200,
                markdown="# AG2\nFull text",
                html="<h1>AG2</h1>",
                links=["https://github.com/ag2ai/ag2"],
            )
        )

    async def test_sparse_response_falls_back_to_requested_url(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json={"markdown": "# AG2"}))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("scrape")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlScrapeResult(url="https://ag2.ai", markdown="# AG2")
        )

    @pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "data:text/plain,hello"])
    async def test_scrape_rejects_unsafe_url_scheme_before_request(self, mock_post: MockPost, url: str) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"url": url}, tool_name="outcrawl_scrape"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("scrape")

        result = _first_data(config)

        assert result == {"error": f"Only http/https URLs are supported; rejected: {url!r}"}
        assert not route.called

    async def test_scrape_params_forwarded(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a",
            config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"),
            tools=[toolkit.scrape(formats=["markdown", "links"], only_main_content=False)],
        )
        await agent.ask("scrape")

        assert _request_body(route) == {
            "url": "https://ag2.ai",
            "formats": ["markdown", "links"],
            "onlyMainContent": False,
        }

    async def test_toolkit_level_scrape_params_applied_to_default_scrape(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test", formats=["html"], only_main_content=False)

        agent = Agent(
            "a", config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"), tools=[toolkit]
        )
        await agent.ask("scrape")

        assert _request_body(route) == IsPartialDict({"formats": ["html"], "onlyMainContent": False})

    async def test_api_error_surfaces(self, mock_post: MockPost) -> None:
        mock_post(
            OUTCRAWL_SCRAPE_URL,
            httpx.Response(400, json={"code": "bad_request", "message": "scrape: url is not a url"}),
        )
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a", config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"), tools=[toolkit]
        )

        with pytest.raises(OutcrawlAPIError, match="bad_request"):
            await agent.ask("scrape")


@pytest.mark.asyncio
class TestMaxCharacters:
    async def test_search_markdown_truncated(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_SCRAPED_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "AG2"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit.search(scrape_results=True, max_characters=5)])
        await agent.ask("search")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlSearchResponse(
                query="AG2",
                results=[
                    OutcrawlSearchResult(
                        url="https://ag2.ai",
                        title="AG2 Framework",
                        snippet="AG2 is an agent framework.",
                        rank=1,
                        markdown="# AG2",
                        truncated=True,
                    )
                ],
            )
        )

    async def test_short_content_not_marked_truncated(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_SCRAPED_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"query": "AG2"}, tool_name="outcrawl_search"))
        agent = Agent("a", config=config, tools=[toolkit.search(scrape_results=True, max_characters=10_000)])
        await agent.ask("search")

        [result] = _first_data(config).results
        assert result.markdown == "# AG2\nFull page"
        assert result.truncated is False

    async def test_scrape_markdown_and_html_truncated(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test", formats=["markdown", "html"], max_characters=4)

        config = TrackingConfig(_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("scrape")

        tool_results_event: ToolResultsEvent = config.mock.call_args_list[1].args[0]
        assert tool_results_event.results[0].result.parts[0] == DataInput(
            OutcrawlScrapeResult(
                url="https://ag2.ai/",
                title="AG2",
                description="Agent framework",
                language="en",
                status_code=200,
                markdown="# AG",
                html="<h1>",
                links=[],
                truncated=True,
            )
        )

    async def test_max_characters_resolved_from_variable(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        config = TrackingConfig(_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"))
        agent = Agent(
            "a",
            config=config,
            tools=[toolkit.scrape(max_characters=Variable())],
            variables={"max_characters": 3},
        )
        await agent.ask("scrape")

        result = _first_data(config)
        assert (result.markdown, result.html, result.links, result.truncated) == ("# A", "<h1", [], True)

    @pytest.mark.parametrize(
        ("max_characters", "expected_links", "truncated"),
        [
            (20, ["https://a.io"], True),
            (24, ["https://a.io", "https://b.io"], False),
        ],
    )
    async def test_scrape_links_truncated(
        self, mock_post: MockPost, max_characters: int, expected_links: list[str], truncated: bool
    ) -> None:
        raw = {**SAMPLE_SCRAPE_RAW, "markdown": None, "html": None, "links": ["https://a.io", "https://b.io"]}
        mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=raw))
        toolkit = OutcrawlToolkit(api_key="test", formats=["links"], max_characters=max_characters)

        config = TrackingConfig(_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"))
        agent = Agent("a", config=config, tools=[toolkit])
        await agent.ask("scrape")

        result = _first_data(config)
        assert result.links == expected_links
        assert result.truncated is truncated


@pytest.mark.asyncio
class TestOutcrawlToolkitVariable:
    async def test_search_resolved(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_SCRAPED_RAW))
        toolkit = OutcrawlToolkit(api_key="test")
        search_tool = toolkit.search(limit=Variable("max_results"), scrape_results=Variable("read_pages"))

        agent = Agent(
            "a",
            config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"),
            tools=[search_tool],
            variables={"max_results": 4, "read_pages": True},
        )
        await agent.ask("search")

        assert _request_body(route) == {"query": "q", "limit": 4, "scrape": True, "formats": ["markdown"]}

    async def test_scrape_resolved(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")
        scrape_tool = toolkit.scrape(formats=Variable("scrape_formats"), only_main_content=Variable())

        agent = Agent(
            "a",
            config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"),
            tools=[scrape_tool],
            variables={"scrape_formats": ["markdown", "html"], "only_main_content": True},
        )
        await agent.ask("scrape")

        assert _request_body(route) == IsPartialDict({"formats": ["markdown", "html"], "onlyMainContent": True})

    async def test_single_string_variable_wrapped_in_list(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a",
            config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"),
            tools=[toolkit.scrape(formats=Variable())],
            variables={"formats": "links"},
        )
        await agent.ask("scrape")

        assert _request_body(route)["formats"] == ["links"]

    async def test_missing_raises(self, mock_post: MockPost) -> None:
        mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")
        search_tool = toolkit.search(limit=Variable())

        agent = Agent(
            "a",
            config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"),
            tools=[search_tool],
        )

        with pytest.raises(KeyError, match="limit"):
            await agent.ask("search")


@pytest.mark.asyncio
class TestIndividualTools:
    async def test_search_tool_passed_alone(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SEARCH_URL, httpx.Response(200, json=SAMPLE_SEARCH_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a",
            config=_tool_call_config({"query": "q"}, tool_name="outcrawl_search"),
            tools=[toolkit.search()],
        )
        await agent.ask("search")

        assert route.called

    async def test_scrape_tool_passed_alone(self, mock_post: MockPost) -> None:
        route = mock_post(OUTCRAWL_SCRAPE_URL, httpx.Response(200, json=SAMPLE_SCRAPE_RAW))
        toolkit = OutcrawlToolkit(api_key="test")

        agent = Agent(
            "a",
            config=_tool_call_config({"url": "https://ag2.ai"}, tool_name="outcrawl_scrape"),
            tools=[toolkit.scrape()],
        )
        await agent.ask("scrape")

        assert route.called
