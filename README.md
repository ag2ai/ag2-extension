<p align="center">
  <a href="https://github.com/ag2ai/ag2">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ag2ai/ag2/fc0150140989d588ad80df0a8c40fe8f5d46cbae/website/logo/ag2-white.svg">
      <img src="https://raw.githubusercontent.com/ag2ai/ag2/fc0150140989d588ad80df0a8c40fe8f5d46cbae/website/logo/ag2.svg" width="150" alt="AG2">
    </picture>
  </a>
</p>

<h1 align="center">AG2 Extensions</h1>

<p align="center">
  <a href="https://github.com/ag2ai/ag2-extensions/actions/workflows/checks.yml">
    <img src="https://github.com/ag2ai/ag2-extensions/actions/workflows/checks.yml/badge.svg?branch=main" alt="Checks">
  </a>
  <a href="https://github.com/ag2ai/ag2-extensions/blob/main/pyproject.toml">
    <img src="https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white" alt="Python 3.11+">
  </a>
  <a href="https://github.com/ag2ai/ag2-extensions/blob/main/LICENSE">
    <img src="https://img.shields.io/badge/License-Apache%202.0-green" alt="Apache 2.0 license">
  </a>
  <a href="https://discord.gg/pAbnFJrkgZ">
    <img src="https://img.shields.io/discord/1153072414184452236?logo=discord&style=flat" alt="AG2 Discord">
  </a>
</p>

<p align="center">
  <a href="#extensions">Extensions</a> ·
  <a href="#getting-started">Getting started</a> ·
  <a href="#development">Contributing</a> ·
  <a href="https://docs.ag2.ai/">AG2 docs</a> ·
  <a href="https://discord.gg/pAbnFJrkgZ">Join Discord</a>
</p>

Give [AG2](https://github.com/ag2ai/ag2) agents a sandbox to run code, set rules for tool calls, or investigate why a run failed. All extensions ship in one Python package. Install only the dependencies you need.

## Extensions

| Extension | What you can do | Extra |
| --- | --- | --- |
| [Monty](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/monty) | Run Python locally in a sandbox without a cloud account. | `monty` |
| [boxd](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/boxd) | Run commands on a reusable machine and keep files between tool calls. | `boxd` |
| [E2B](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/e2b) | Run code and shell commands in a cloud sandbox built from an E2B template. | `e2b` |
| [Tenki](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/tenki) | Run commands in a cloud sandbox with configurable CPU, memory, and disk limits. | `tenki` |
| [TealTiger](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/tealtiger) | Restrict tools, validate arguments, and rate-limit calls without a second model. | None |
| [Compaction verifier](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/compaction_verifier) | Compare blocked and repeated tool calls with full and compacted conversation histories. | None |
| [mi4afa](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/mi4afa) | Use model activations to identify which agent and turn likely caused a failure. | `mi4afa` |
| [AFALens](https://github.com/ag2ai/ag2-extensions/tree/main/ag2_extensions/afalens) | Identify the responsible agent, decisive step, and error mode in a failed run using a single language model. | `afalens` |

## Getting started

### Installation

Use **Python 3.11+**. This command installs the package from GitHub with the Monty extra and a compatible version of AG2 (`>=1.4.4,<2`):

```sh
python -m pip install "ag2-extensions[monty] @ https://github.com/ag2ai/ag2-extensions/archive/refs/heads/main.zip"
```

Replace `[monty]` with another extra or combine extras like `[monty,e2b]`. For TealTiger and the compaction verifier, remove `[monty]` from the command.

From a local checkout, use `python -m pip install .` for the base package or `python -m pip install ".[monty]"` for the examples below.

Import extensions from `ag2_extensions` (for example, `ag2_extensions.monty`) and core tools from `ag2.tools`.

### Run Python locally

Try the sandbox before connecting a model. This script prints `385`, the sum of the first ten squares. It needs no API key.

```python
import asyncio

from ag2_extensions.monty import MontyEnvironment


async def main() -> None:
    async with MontyEnvironment() as env, env.open_interpreter() as sandbox:
        result = await sandbox.run_code("sum(n * n for n in range(1, 11))", "python")
        print(result.output)


asyncio.run(main())
```

### Give an agent a rate-limited Python tool

`SandboxCodeTool` lets the agent run Python in Monty. TealTiger limits the tool to five calls in a rolling 60-second window. If the agent makes a sixth call, it waits until a slot opens.

For this example, install the OpenAI adapter and set `OPENAI_API_KEY` in your environment. The [AG2 quick start](https://docs.ag2.ai/docs/user-guide/quick-start/) covers model setup.

```sh
python -m pip install "ag2[openai]>=1.4.4,<2"
```

```python
import asyncio

from ag2 import Agent
from ag2.config import OpenAICompletionsConfig
from ag2.tools import SandboxCodeTool

from ag2_extensions.monty import MontyEnvironment
from ag2_extensions.tealtiger import GovernancePolicy, TealTigerMiddleware


async def main() -> None:
    limits = TealTigerMiddleware(
        policies=[GovernancePolicy.rate_limit(max_calls=5, window_seconds=60)]
    )
    async with MontyEnvironment() as env:
        agent = Agent(
            "analyst",
            config=OpenAICompletionsConfig(model="gpt-4o-mini"),
            tools=[SandboxCodeTool(env)],
            middleware=[limits],
        )
        reply = await agent.ask("Use Python to sum the squares of the integers from 1 to 100.")
        print(reply.body)


asyncio.run(main())
```

Monty starts a fresh Python session for each call. To share state across successful calls in the same agent turn, use `MontyEnvironment(scope="turn")`. This requires [AG2 turn state support](https://github.com/ag2ai/ag2/pull/3884), which AG2 1.4.4 does not provide.

If your AG2 version includes [`CodeModeTool`](https://github.com/ag2ai/ag2/blob/6346fada8fead39e76f310752ae200e0415337e6/website/docs/user-guide/tools/code_execution.mdx#call-host-functions-from-python), Monty programs can call the host functions you select. Use the default `scope="call"` for Code Mode.

### Diagnose a failed run with AFALens

Install the `afalens` extra and choose a Llama, Qwen2, or Qwen3 chat model. AFALens uses the same model to identify the responsible agent, locate the decisive step, and check which of your error definitions fits that step. It requires no training data.

In this example the analyst makes a calculation error and the writer repeats the answer.

```python
from transformers import AutoModelForCausalLM, AutoTokenizer

from ag2_extensions.afalens import (
    AFALensAttributor,
    Conversation,
    ErrorMode,
    Event,
    afalens_failure_attribution,
)

model_id = "Qwen/Qwen3-0.6B"
tokenizer = AutoTokenizer.from_pretrained(model_id)
model = AutoModelForCausalLM.from_pretrained(model_id, attn_implementation="sdpa").eval()
modes = [
    ErrorMode("math", "Arithmetic error", "The calculation gives a wrong numerical result."),
    ErrorMode("task", "Task misunderstanding", "The answer solves a different problem."),
    ErrorMode("copy", "Copying error", "A value is transcribed incorrectly."),
]
attributor = AFALensAttributor(model, tokenizer, modes)
run = Conversation.sequential(
    "Add 12, 18 and 20.",
    [Event("Analyst", "12 + 18 + 20 = 60."), Event("Writer", "The sum is 60.")],
)
print(attributor.attribute(run))

scorer = afalens_failure_attribution(attributor, assume_sequential=True)
```

For recorded AG2 runs, pass `scorers=[scorer]` to `ag2.eval.evaluate_traces` with the task in `inputs["input"]`. The scorer puts the error mode in `Feedback.value` and the full `Attribution` in `Feedback.detail`. Its zero-based `decisive_step` points into the original `trace.events`, including any skipped events in the numbering.

Use `assume_sequential=True` when each agent saw every previous action. For parallel runs, supply `visibility` instead. This callback maps each retained trace index to all earlier indices visible to that action. For example, `visibility=lambda trace: {0: (), 1: (), 2: (0, 1)}` describes two independent actions followed by one that sees both.

Use a fast tokenizer with a chat template and distinct single tokens for ` Yes` and ` No`. Choose at least two category names with distinct token sequences, none a prefix of another. To inspect per-event scores, category scores, and token counts, call `attributor.diagnose(run)`.

## Development

From the repository root, use [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/):

```sh
uv sync --locked          # Install development tools and SDKs without PyTorch
just lint                 # Run Ruff, formatting, and spelling checks
just mypy                 # Type-check the package and tests
just test                 # Install all extras and run pytest
just test-cov             # Include branch coverage and write coverage.xml
just prek                 # Run hooks on staged files
just prek-all             # Run hooks on all tracked files
just prek-install         # Install prek Git hooks locally (optional)
```

To test one extension without installing the other SDKs:

```sh
uv run --locked --no-default-groups --group test --extra monty pytest tests/monty
```

## License

AG2 Extensions is licensed under the [Apache License 2.0](https://github.com/ag2ai/ag2-extensions/blob/main/LICENSE).
