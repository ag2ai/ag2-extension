# ClickHouse Loom

`LoomMemory` manages a connection to a self-hosted [ClickHouse Loom](https://github.com/ClickHouse/loom) server and holds the shared memory settings. `LoomMemoryToolkit` lets an agent search and save memories. `LoomRecallPolicy` automatically searches for the latest user message and adds matches to the prompt before each model call. You can use either one independently or both together.

Loom stores shared memory, document search, and a code index on one server. This extension calls the `clickhouse-loom` client (`memory.search` and `memory.set`). It does not start a server.

## Installation

```sh
python -m pip install "ag2-extension[loom]"
```

The `loom` extra installs the compatible `clickhouse-loom` client.

Point the client at your server with `LOOM_BASE_URL` (the default is `http://localhost:7777`). A team server also needs `LOOM_API_KEY` or a `loom login` session. A single-user install on localhost needs neither.

## Usage

Install the Anthropic adapter and set `ANTHROPIC_API_KEY` in your environment. Choose a model available to your account. Run the example in a notebook or inside an async function.

```sh
python -m pip install "ag2[anthropic]>=1.4.5,<2"
```

```python
from ag2 import Agent
from ag2.config import AnthropicConfig
from ag2_extension.loom import LoomMemory, LoomMemoryToolkit, LoomRecallPolicy


async with LoomMemory(org="acme", namespace="support", user_id="alice") as memory:
    assistant = Agent(
        "assistant",
        config=AnthropicConfig(model="claude-sonnet-5"),
        tools=[LoomMemoryToolkit(memory)],
        middleware=[LoomRecallPolicy(memory)],
    )
    reply = await assistant.ask("When is the deploy window?")
    print(reply.body)
```

`LoomMemory` shares one client between both tools and recall. It reads `LOOM_BASE_URL` and `LOOM_API_KEY` by default, or accepts `base_url` and `api_key`. `async with` creates the client on entry, then flushes pending writes and closes the client on exit. Without a context manager, the first search or save creates the client. Call `await memory.close()` in a `finally` block.

`LoomMemory` disables the SDK's automatic runs even when `LOOM_AUTO_RUN=1`: an automatic run can store the first search query as its goal. If you already manage an async `loom.Agent`, pass it as `LoomMemory(client, user_id="alice")` instead of supplying connection options. `LoomMemory` never closes or reconfigures a client you supply. For recall, construct that client with `auto_run=False`; the policy rejects clients with automatic runs enabled.

## Tools

| Tool | Description |
| :--- | :--- |
| `loom_search` | Search this namespace and return the strongest memories |
| `loom_save` | Save one memory under a stable key |

`loom_search` takes the query. `loom_save` takes `memory_key`, `value`, and an optional `files` list of repository-relative paths. Omit `files` and Loom detects paths from the text. Pass an empty list to clear stored paths.

Use `tools=[LoomMemoryToolkit(memory)]` for both tools. To give the model only one tool, create `toolkit = LoomMemoryToolkit(memory)` and pass `tools=[toolkit.search()]` or `tools=[toolkit.save()]`. These methods build AG2 tools; they do not issue requests.

Set `user_id`, `tags`, `top_k` (1–500, default 5), and `honour_abstain` on `LoomMemory`. Both the toolkit and the policy inherit these defaults. You can override them for individual tools without changing recall:

```python
toolkit = LoomMemoryToolkit(memory)
tools = [toolkit.search(top_k=10, tags=["ops"]), toolkit.save(tags=["decisions"])]
```

`honour_abstain=True` returns no hits when Loom abstains, and drops hits below Loom's floor. Set it to `False` to keep those hits and read the `abstain` flag yourself.

Without a configured `user_id`, searches span users in the namespace. Unscoped writes use Loom's default identity. A user ID must be non-empty, have no leading or trailing whitespace, and not be `-` or `*`. Use a non-empty list of non-blank tags. `tags=[]` and `tags=[""]` are rejected because Loom can interpret them as no filter. Omit `tags` on `LoomMemory` for unfiltered searches. An empty `files` list is still valid.

`toolkit.search()` accepts a `Variable` for `user_id`, `tags`, `top_k`, and `honour_abstain`. `toolkit.save()` accepts one for `user_id` and `tags`. On both factories, `None` for `user_id` or `tags` inherits the `LoomMemory` setting. If a user variable resolves to `None` without a configured user, the tool refuses the call rather than silently dropping the user filter.

### Multiple users

Create a separate memory, policy and conversation history for each authenticated user, as in the example above. Set `user_id` on `LoomMemory` from the application's authenticated identity. Tool overrides, including `Variable`, **do not change recall**. If the tool searches as Bob but recall runs as Alice, the model can see both users' memories. Use server-side access controls as well: filters are not authorization.

## Recall

Register `middleware=[LoomRecallPolicy(memory)]` before any trimming middleware. Recall checks each model request separately. It skips empty, service-only and multipart requests without repeating an earlier query. A later single text message from `run.enqueue()` is eligible even when the initial request was skipped.

On AG2 1.4.5, an empty `ask(stream=stream)` can cause queued service text to be stored as user input. Direct registration preserves the service origin before AG2 merges the inbox and records the request, so `Agent.resume()` skips it too.

If you start an empty `agent.run()` and a middleware waits for input in `on_turn`, put it **before recall**: `middleware=[wait_for_input, LoomRecallPolicy(memory)]`. Otherwise, a `run.enqueue()` during that wait can arrive after recall has classified the empty request as service input. AG2 then records the message as service input and skips recall, including on replay.

**Only enable recall on replay if you trust the recorded message origins.** For older or imported histories that may label service text as user input, resume with an agent without recall. The original origin cannot be recovered from those events. Using the policy inside a generic `AssemblerMiddleware` also skips the pre-merge check; use that form only if the application guarantees a user request on every turn.

`LoomRecallPolicy` and `loom_search` pass `auto_touch=False` to avoid updating recall counters or reinforcement. Recall searches again before each model call, including after a tool result. One explicit `loom_search` between two model calls therefore makes three searches. After `loom_save`, the next search may still precede indexing. If a recall request fails, the exception propagates and the model is not called.

The policy adds one `## Relevant memories from Loom` section, up to 8,192 characters including the heading. It skips blank hits and hits that do not fit, and adds nothing if none fit. Each remaining hit is quoted as a JSON string with its original whitespace and labeled as untrusted data. This formatting does not prevent prompt injection. Only enable automatic recall for sources you trust to influence the model's system prompt. For other sources, register just `toolkit.search()` and review results before acting on them.

Create a separate `LoomRecallPolicy(memory)` for each conversation. Override settings for recall alone with `LoomRecallPolicy(memory, top_k=3)`. For automatic recall without model-controlled tools, keep the middleware and omit `tools` from the example. For tools without automatic recall, omit the middleware.

A `SyncAgent` is refused. When Loom session protection blocks an automatic search, `AutomaticCaptureSuppressed` propagates to the caller. A turn with no eligible query makes no search and does not trigger that exception.

## Results

`loom_search` returns a `LoomSearchResponse`:

| Field | Description |
| :--- | :--- |
| `query` | The query the tool sent |
| `abstain` | True when Loom's best hit was too weak to answer from |
| `hits` | List of `LoomMemoryHit` (`memory_key`, `content`, `similarity`, `code_state`) |

`similarity` is the cosine similarity of the row to the query, from 0 to 1. `code_state` is the server's comparison of linked code with the indexed head (`fresh`, `moved`, `changed`, `unresolved`, `missing`, or `unlinked`). It is empty when the memory names no indexed code.

`loom_save` returns a `LoomSaveResponse`:

| Field | Description |
| :--- | :--- |
| `memory_key` | The key that was written |
| `version` | The stored revision, or None when the receipt has none |
| `coalesced` | True when the client folded this write into a bulk set |
| `noop` | True when the server stored nothing |
| `conflict_verdict` | The server's write-time verdict, or empty when it sent none |

A save returns when the server accepts the write. A following search can miss it until Loom finishes indexing that key.

Maintainer: Mohammad Lareb Zafar ([@zlareb1](https://github.com/zlareb1)).
