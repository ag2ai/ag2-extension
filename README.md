<p align="center">
  <a href="https://github.com/ag2ai/ag2">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/ag2ai/ag2/fc0150140989d588ad80df0a8c40fe8f5d46cbae/website/logo/ag2-white.svg">
      <img src="https://raw.githubusercontent.com/ag2ai/ag2/fc0150140989d588ad80df0a8c40fe8f5d46cbae/website/logo/ag2.svg" width="150" alt="AG2">
    </picture>
  </a>
</p>

<h1 align="center">AG2 Extension</h1>

<p align="center">
  <a href="https://github.com/ag2ai/ag2-extension/actions/workflows/checks.yml">
    <img src="https://github.com/ag2ai/ag2-extension/actions/workflows/checks.yml/badge.svg?branch=main" alt="Checks">
  </a>
  <a href="https://github.com/ag2ai/ag2-extension/blob/main/pyproject.toml">
    <img src="https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white" alt="Python 3.11+">
  </a>
  <a href="https://github.com/ag2ai/ag2-extension/blob/main/LICENSE">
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

Give [AG2](https://github.com/ag2ai/ag2) agents a sandbox to run code, search the web, or talk to other agents over NLIP. You can also set rules for tool calls and investigate why a run failed. All extensions ship in one Python package. Install only the dependencies you need.

## Extensions

| Extension | What you can do | Extra |
| --- | --- | --- |
| [Monty](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/monty) | Run Python locally in a sandbox without a cloud account. | `monty` |
| [boxd](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/boxd) | Run commands on a reusable machine and keep files between tool calls. | `boxd` |
| [Daytona](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/daytona) | Run code and commands in a [Daytona](#daytona) sandbox on Cloud v2 or a self-hosted v0 server. | `daytona` |
| [Docker](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/docker) | Run code and commands in a reusable container on a running Docker engine. | `docker` |
| [E2B](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/e2b) | Run code and shell commands in a cloud sandbox built from an E2B template. | `e2b` |
| [Tenki](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/tenki) | Run commands in a cloud sandbox with configurable CPU, memory, and disk limits. | `tenki` |
| [NLIP](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/nlip) | Serve an agent over NLIP or use a remote NLIP agent as a model provider. | `nlip` |
| [TealTiger](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/tealtiger) | Restrict tools, validate arguments, and rate-limit calls without a second model. | None |
| [Compaction verifier](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/compaction_verifier) | Compare blocked and repeated tool calls with full and compacted conversation histories. | None |
| [mi4afa](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/mi4afa) | Use model activations to identify which agent and turn likely caused a failure. | `mi4afa` |
| [AFALens](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/afalens) | Identify the responsible agent, decisive step, and error mode in a failed run using a single language model. | `afalens` |

### Search toolkits

Import these tools from [`ag2_extension.tools.search`](https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/tools/search). An extra installs a provider's SDK, not its API key.

| Toolkit | What you can do | Extra |
| --- | --- | --- |
| `ExaToolkit` | Search the web, find similar pages, fetch content, and get answers with citations. | `exa` |
| `FirecrawlToolkit` | Search the web and news, or read a page as Markdown, HTML, or links. | `firecrawl` |
| `GlasserToolkit` | Search the web and look up people and companies. | None |
| `KeenableSearchToolkit` | Search the web and fetch pages without an API key. | None |
| `SerplySearchToolkit` | Search the web, news, and scholarly publications. | None |
| `TinyFishSearchToolkit` | Search the web and extract content from browser-rendered pages. | `tinyfish` |
| `XquikSearchToolkit` | Search public posts on X. | None |

## Getting started

### Installation

Use **Python 3.11+**. Install [`ag2-extension`](https://pypi.org/project/ag2-extension/) with the Monty extra and a compatible version of AG2 (`>=1.4.5,<2`):

```sh
python -m pip install "ag2-extension[monty]"
```

Replace `[monty]` with another extra or combine extras like `[docker,exa,nlip]`. For entries marked **None**, install `ag2-extension` without extras.

From a local checkout, use `python -m pip install .` for the base package or `python -m pip install ".[monty]"` for the examples below.

### Migrate existing imports

Replace `ag2.extensions` with `ag2_extension`. Keep the rest of the module path and the class names unchanged. Core tools still come from `ag2.tools`.

```diff
 from ag2.tools import SandboxShellTool
-from ag2.extensions.docker import DockerEnvironment
-from ag2.extensions.nlip import NlipConfig, NlipServer
-from ag2.extensions.tools.search import ExaToolkit
+from ag2_extension.docker import DockerEnvironment
+from ag2_extension.nlip import NlipConfig, NlipServer
+from ag2_extension.tools.search import ExaToolkit
```

### Daytona

`ag2-extension[daytona]` installs Daytona SDK 2.x with both API clients. `DaytonaEnvironment` uses Cloud v2 by default. Pass `api_url` to connect to a self-hosted v0 server.

```python
from ag2_extension.daytona import DaytonaEnvironment

cloud = DaytonaEnvironment()  # The SDK reads DAYTONA_API_KEY.
self_hosted = DaytonaEnvironment(
    api_url="https://daytona.example.org/api",
    api_key="<your-self-hosted-api-key>",
)
```

You can pass `api_key` directly for either server. If you omit `api_url`, the extension checks `DAYTONA_API_URL` for a self-hosted server before selecting Cloud v2.

On self-hosted v0, `snapshot` selects a native snapshot. Use a registry reference for `image`. As before, `resources` applies only to `image`, and the server controls sandbox lifetime.

When moving from `ag2-extension` 0.1.0 to Cloud v2, check these arguments:

| Argument | On Daytona v2 |
| --- | --- |
| `api_url` | Omit for Cloud v2. Both standard Cloud URLs also select v2. Set `DAYTONA_V2_API_URL` for a regional or test v2 endpoint. |
| `snapshot` | Exact name or ID of an image pulled, built or captured on Daytona v2. Names are not rewritten. Daytona copies v0 snapshots to v2 as images, but a copied one cannot be started yet. Pass the image it was made from as `image` instead. |
| `image` | A registry reference, as before. Replace `daytona.Image` with `daytona.v2.ImageBuilder`. |
| `resources` | Same units. It now also applies when you don't set `image`. |
| `lifetime` | New. Daytona v2 deletes every sandbox after a set time, even one in use. The default is a day. |
| `create_timeout` | New. Seconds a sandbox has to start, including its image and the wait for free capacity. The default is 300. |

Daytona's default image has Python and Bash but no Node.js. To run JavaScript, use an image such as `node:22`. Commands start in the image's working directory, which is `/root` in the default image. The v2 SDK reads environment variables from the running process, not from `.env` files.

### Run Python locally

Try the sandbox before connecting a model. This script prints `385`, the sum of the first ten squares. It needs no API key.

```python
import asyncio

from ag2_extension.monty import MontyEnvironment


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
python -m pip install "ag2[openai]>=1.4.5,<2"
```

```python
import asyncio

from ag2 import Agent
from ag2.config import OpenAICompletionsConfig
from ag2.tools import SandboxCodeTool

from ag2_extension.monty import MontyEnvironment
from ag2_extension.tealtiger import GovernancePolicy, TealTigerMiddleware


async def main() -> None:
    limits = TealTigerMiddleware(policies=[GovernancePolicy.rate_limit(max_calls=5, window_seconds=60)])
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

Monty starts a fresh Python session for each call. To share state across successful calls in the same agent turn, use `MontyEnvironment(scope="turn")`.

If your AG2 version includes [`CodeModeTool`](https://github.com/ag2ai/ag2/blob/6346fada8fead39e76f310752ae200e0415337e6/website/docs/user-guide/tools/code_execution.mdx#call-host-functions-from-python), Monty programs can call the host functions you select. Use the default `scope="call"` for Code Mode.

### Diagnose a failed run with AFALens

Install the `afalens` extra from a local checkout with `python -m pip install ".[afalens]"` and choose a Llama, Qwen2, or Qwen3 chat model. AFALens uses the same model to identify the responsible agent, locate the decisive step, and check which of your error definitions fits that step. It requires no training data.

In this example the analyst makes a calculation error and the writer repeats the answer.

```python
from transformers import AutoModelForCausalLM, AutoTokenizer

from ag2_extension.afalens import (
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

AG2 Extension is licensed under the [Apache License 2.0](https://github.com/ag2ai/ag2-extension/blob/main/LICENSE).
