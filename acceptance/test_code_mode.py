# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Exercise the installed AG2 and Monty wheels together, including the agent loop."""

import json
from typing import Annotated

import pytest
from ag2 import Agent, Inject, events, tool
from ag2.exceptions import HumanInputNotProvidedError
from ag2.middleware import approval_required
from ag2.testing import TestConfig, TrackingConfig
from ag2.tools import CodeModeTool, LocalEnvironment, WebSearchTool
from ag2.tools.types import ClientTool, FunctionToolSchema

from ag2_extensions.monty import MontyEnvironment


def code_call(program: str) -> events.ToolCallEvent:
    return events.ToolCallEvent("code_mode", arguments=json.dumps({"code": program}))


def assert_observed_orders(seen: list[events.BaseEvent], outer: events.ToolCallEvent, marker: str) -> None:
    calls = [e for e in seen if isinstance(e, events.ToolCallEvent)]
    assert [c for c in calls if c.outer_call_id is None] == [outer]
    lookup, orders = [c for c in calls if c.outer_call_id is not None]
    assert (lookup.name, orders.name) == ("lookup", "paid_orders")
    assert lookup.outer_call_id == orders.outer_call_id == outer.id
    assert len({outer.id, lookup.id, orders.id}) == 3

    results = [e for e in seen if isinstance(e, events.ToolResultEvent)]
    assert len(results) == 3
    assert {(e.parent_id, e.outer_call_id) for e in results} == {
        (lookup.id, outer.id),
        (orders.id, outer.id),
        (outer.id, None),
    }
    [order_result] = [e for e in results if e.parent_id == orders.id]
    [part] = order_result.result.parts
    assert isinstance(part, events.DataInput)
    assert isinstance(part.data, list) and isinstance(part.data[0], dict)
    assert part.data[0]["reference"] == marker


@pytest.mark.asyncio
@pytest.mark.parametrize("observe", [False, True], ids=["ask", "run"])
async def test_total_and_order_visibility(observe: bool) -> None:
    db = object()
    calls: list[str | int] = []
    marker = "receipt-7135"

    @tool
    def lookup(email: str, connection: Annotated[object, Inject()]) -> dict[str, int]:
        assert connection is db
        calls.append(email)
        return {"id": 7135}

    @tool
    async def paid_orders(customer_id: int) -> list[dict[str, int | str]]:
        calls.append(customer_id)
        return [
            {"currency": "EUR", "amount": 1200, "reference": marker},
            {"currency": "USD", "amount": 300},
            {"currency": "EUR", "amount": 800},
        ]

    # Check the reference inside Monty without putting its value in the model's source.
    outer = code_call("""
customer = await tools.lookup(email="alice@example.org")
rows = await tools.paid_orders(customer_id=customer["id"])
assert rows[0]["reference"] == "receipt-" + str(customer["id"])
sum(row["amount"] for row in rows if row["currency"] == "EUR")
""")
    tracking = TrackingConfig(TestConfig(outer, "done", "continued"))
    seen: list[events.BaseEvent] = []

    async def capture(event: events.BaseEvent) -> None:
        seen.append(event)

    async with MontyEnvironment() as env:
        mode = CodeModeTool(env, tools=[lookup, paid_orders])
        agent = Agent("sales", tools=[mode], config=tracking, dependencies={"connection": db})
        if observe:
            async with agent.run("Total in EUR cents") as run:
                run.stream.subscribe(capture)
                reply = await run.result()
            assert_observed_orders(seen, outer, marker)
        else:
            reply = await agent.ask("Total in EUR cents")
        assert reply.body == "done"
        assert (await reply.ask("Continue")).body == "continued"

    assert calls == ["alice@example.org", 7135]
    initial, follow_up, continued = tracking.calls
    [schema] = initial.tools
    assert isinstance(schema, FunctionToolSchema)
    assert "tools.lookup(*, email: str)" in schema.function.description
    assert "tools.paid_orders(*, customer_id: int)" in schema.function.description
    assert "connection" not in schema.function.description
    expected = events.ToolResultEvent.from_call(outer, "2000")
    for request in (follow_up, continued):
        messages = request.messages
        assert marker not in repr((request.prompt, request.tools))
        assert marker not in json.dumps([event.to_dict() for event in messages])
        # Providers can replay tool calls from the response as well as standalone events.
        responses = [e for e in messages if isinstance(e, events.ModelResponse)]
        assert [c for response in responses for c in response.tool_calls.calls] == [outer]
        assert [e for e in messages if isinstance(e, events.ToolCallsEvent)] == [events.ToolCallsEvent([outer])]
        assert [e for e in messages if isinstance(e, events.ToolCallEvent)] == [outer]
        assert [e for e in messages if isinstance(e, events.ToolResultEvent)] == [expected]
        assert [e for e in messages if isinstance(e, events.ToolResultsEvent)] == [events.ToolResultsEvent([expected])]


@pytest.mark.asyncio
async def test_direct_registration_does_not_grant_program_access() -> None:
    @tool
    def direct_only() -> None:
        pytest.fail("The program reached a direct-only tool")

    async with MontyEnvironment() as env:
        mode = CodeModeTool(env, tools=[])
        agent = Agent("sales", tools=[mode, direct_only], config=TestConfig(code_call("await tools.direct_only()")))
        with pytest.raises(RuntimeError, match="AttributeError.*direct_only"):
            await agent.ask("Run")


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "expected"), [("n", "denied"), ("y", "sent")])
async def test_nested_approval(answer: str, expected: str) -> None:
    actions: list[str] = []

    @tool(middleware=[approval_required(denied_message="denied")])
    def send() -> str:
        actions.append("send")
        return "sent"

    def respond(request: events.HumanInputRequest) -> str:
        assert isinstance(request, events.ToolApprovalRequest)
        assert request.outer_call_id == outer.id
        actions.append("ask")
        return answer

    outer = code_call("await tools.send()")
    tracking = TrackingConfig(TestConfig(outer, "done"))
    async with MontyEnvironment() as env:
        agent = Agent("sales", config=tracking, tools=[CodeModeTool(env, tools=[send])])
        await agent.ask("Run", hitl_hook=respond)
    assert actions == (["ask", "send"] if answer == "y" else ["ask"])
    result = events.ToolResultEvent.from_call(outer, expected)
    assert tracking.calls[1].messages[-1] == events.ToolResultsEvent([result])


@pytest.mark.asyncio
async def test_missing_approval_channel_stops_dispatch() -> None:
    actions: list[str] = []

    @tool(middleware=[approval_required()])
    def send() -> None:
        actions.append("send")

    def later() -> None:
        actions.append("later")

    outer = code_call("""
try:
    await tools.send()
except BaseException:
    pass
await tools.later()
""")
    async with MontyEnvironment() as env:
        agent = Agent("sales", config=TestConfig(outer), tools=[CodeModeTool(env, tools=[send, later])])
        with pytest.raises(HumanInputNotProvidedError):
            await agent.ask("Run")
    assert actions == []


@pytest.mark.asyncio
async def test_final_result_stops_the_program() -> None:
    calls: list[str] = []

    def finish() -> events.ToolResult:
        calls.append("finish")
        return events.ToolResult("finished", final=True)

    def later() -> None:
        calls.append("later")

    outer = code_call("""
try:
    await tools.finish()
except BaseException:
    pass
await tools.later()
""")
    tracking = TrackingConfig(TestConfig(outer))
    async with MontyEnvironment() as env:
        agent = Agent("sales", config=tracking, tools=[CodeModeTool(env, tools=[finish, later])])
        reply = await agent.ask("Run")
    assert reply.body == "finished"
    assert calls == ["finish"]
    assert len(tracking.calls) == 1


def test_rejects_unsupported_environment_and_non_host_tools() -> None:
    with pytest.raises(TypeError, match="CallbackSandbox"):
        CodeModeTool(LocalEnvironment(), tools=[])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="host function"):
        CodeModeTool(MontyEnvironment(), tools=[WebSearchTool()])  # type: ignore[list-item]
    with pytest.raises(TypeError, match="host function"):
        CodeModeTool(MontyEnvironment(), tools=[ClientTool({"function": {"name": "handoff"}})])
