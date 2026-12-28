# Total paid orders with Code Mode and Monty

This example uses the AG2 candidate from [ag2ai/ag2#3956](https://github.com/ag2ai/ag2/pull/3956) and the Monty backend from [ag2ai/ag2-extensions#14](https://github.com/ag2ai/ag2-extensions/pull/14). The [Code Mode CI job](../.github/workflows/checks.yml) pins the AG2 commit and tests both candidate wheels in a fresh environment. Verification against a published pair is pending.

## Run the example

Use an environment with both candidate wheels installed and the extension's `monty` extra enabled. `TestConfig` supplies the model's tool call and final message, so this example needs no API key. The script prints the actual tool result, `2000` EUR cents.

```python
import asyncio
import json

from ag2 import Agent, events
from ag2.testing import TestConfig, TrackingConfig
from ag2.tools import CodeModeTool
from ag2_extensions.monty import MontyEnvironment


def lookup(email: str) -> dict[str, int]:
    return {"id": 7135}


async def paid_orders(customer_id: int) -> list[dict[str, int | str]]:
    return [
        {"amount": 1200, "currency": "EUR"},
        {"amount": 300, "currency": "USD"},
        {"amount": 800, "currency": "EUR"},
    ]


program = """
customer = await tools.lookup(email="alice@example.org")
rows = await tools.paid_orders(customer_id=customer["id"])
sum(row["amount"] for row in rows if row["currency"] == "EUR")
"""


async def main() -> None:
    call = events.ToolCallEvent("code_mode", arguments=json.dumps({"code": program}))
    tracking = TrackingConfig(TestConfig(call, "done"))
    async with MontyEnvironment() as env:
        mode = CodeModeTool(env, tools=[lookup, paid_orders])
        agent = Agent("sales", config=tracking, tools=[mode])
        await agent.ask("Total in EUR cents")

    batch = tracking.calls[1].messages[-1]
    assert isinstance(batch, events.ToolResultsEvent)
    [result] = batch.results
    [part] = result.result.parts
    assert isinstance(part, events.TextInput)
    print(part.content)


asyncio.run(main())
```

The program passes the customer ID between the two functions. The next model request contains the outer call and its result. The individual rows stay out of subsequent requests unless the program prints or returns them. Observers subscribed to `Agent.run` can see the rows. Each child call carries the outer call's ID in `outer_call_id`, and its result identifies the child in `parent_id`.

## Limits

- Use a callback-capable interpreter and Monty's default call scope. Each program starts fresh. Turn snapshots and the command-only local environment are unsupported.
- Select host functions explicitly. Both synchronous and asynchronous functions are called with `await` and keyword arguments. Direct registration on the agent alone grants no program access. Provider tools and client handoffs are unsupported.
- Return a JSON-compatible value or a single text or data part. Multipart and media results are unsupported.
- Host approval middleware still runs. Supply a human input hook for gated operations. Denial returns the configured message. A missing approval channel stops the turn.
- A final result ends execution even inside a broad exception handler. Set the overall deadline with `CodeModeTool(..., timeout=...)`. Cancellation cannot undo side effects already performed.

## Reproduce the acceptance tests

From this repository root, set `AG2_SOURCE` to an AG2 checkout at the commit pinned in the CI job. Run these commands in Bash with `uv` installed.

```bash
work=$(mktemp -d)
uv build --wheel --out-dir "$work" "${AG2_SOURCE:?Set AG2_SOURCE to the pinned AG2 checkout}"
uv build --wheel --out-dir "$work"
uv venv --python 3.11 "$work/env"
extension=("$work"/ag2_extensions-*.whl)
uv pip install --python "$work/env/bin/python" --group test "$work"/ag2-*.whl "${extension[0]}[monty]"
"$work/env/bin/python" -I -m pytest --import-mode=importlib acceptance/test_code_mode.py tests/monty
```

[The tests](test_code_mode.py) run the calculation through both `Agent.ask` and an observed `Agent.run`. They check the customer ID, child calls, approval decisions, final results, and what the model sees after continuation. This suite runs separately from the default tests so the base package can still support AG2 releases without Code Mode.
