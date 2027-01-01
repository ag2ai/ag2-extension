# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import json
from typing import TYPE_CHECKING

from ag2 import Agent
from ag2.events import ModelRequest, TextInput, ToolCallEvent, ToolResultsEvent
from ag2.testing import TestConfig, TrackingConfig
from ag2.tools.final import FunctionToolSchema

from tests._helpers import assert_tool_round

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ag2 import Context
    from ag2.events import ToolResult
    from ag2.tools.final import FunctionDefinition
    from ag2.tools.tool import Tool


async def functions(tool: "Tool", context: "Context") -> list["FunctionDefinition"]:
    definitions = []
    for schema in await tool.schemas(context):
        assert isinstance(schema, FunctionToolSchema)
        definitions.append(schema.function)
    return definitions


async def invoke(
    tool: "Tool",
    name: str,
    arguments: "Mapping[str, object]",
    *,
    variables: "Mapping[str, object] | None" = None,
) -> "ToolResult":
    """Return the successful tool result as received by the model on the second turn."""
    call = ToolCallEvent(name=name, arguments=json.dumps(arguments), id="call-1")
    config = TrackingConfig(TestConfig(call, "done"))
    await Agent("loom", config=config, tools=[tool]).ask("search", variables=variables)

    first, follow_up = config.calls
    assert first.messages == (ModelRequest([TextInput("search")]),)
    results = follow_up.messages[-1]
    assert isinstance(results, ToolResultsEvent)
    [event] = results.results
    assert_tool_round(first, follow_up, call, event.result)
    return event.result
