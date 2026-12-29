# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Bind a Monty module to one execution of the AG2 host callback."""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from keyword import iskeyword
from typing import Any
from unicodedata import is_normalized

from ag2.tools.code import CodeRunResult
from ag2.tools.sandbox import HostCallback
from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError
from pydantic_monty import AsyncMontySession, CollectString, ExternalModule, MontyComplete

_json_object = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))


# Monty converts functions to display strings on the way out of the worker.
# Filter whole bindings before that conversion, including nested references.
_EXPORT_DATA = """
def _monty_export(bindings):
    import json
    data = {}
    for name, value in bindings.items():
        if name.startswith("_") or name == "tools" or name in _monty_inputs:
            continue
        try:
            encoded = json.dumps(value, allow_nan=False)
        except (TypeError, ValueError):
            continue
        if json.loads(encoded) == value:
            data[name] = value
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))

_monty_export(locals())
"""


async def export_data(session: AsyncMontySession, inputs: dict[str, Any]) -> bytes | None:
    # Even locals() can be shadowed. Never resume a request for host work
    # during export or let output from this internal feed escape to stdout.
    step = await session.feed_start(
        _EXPORT_DATA,
        inputs={"_monty_inputs": list(inputs)},
        skip_type_check=True,
        print_callback=CollectString(max_bytes=1),
    )
    if not isinstance(step, MontyComplete):
        return None
    encoded = step.output
    return encoded.encode("utf-8") if isinstance(encoded, str) else None


def load_data(snapshot: bytes) -> dict[str, JsonValue]:
    # Validate independently on the host. Only public identifiers can be
    # supplied as inputs or included in the optional type checker's stubs.
    data = _json_object.validate_json(snapshot)
    return {name: value for name, value in data.items() if name != "tools" and _public_name(name)}


def _public_name(name: str) -> bool:
    return name.isidentifier() and is_normalized("NFKC", name) and not iskeyword(name) and not name.startswith("_")


async def run_with_tools(
    names: Sequence[str],
    callback: HostCallback,
    execute: Callable[[ExternalModule], Coroutine[Any, Any, tuple[CodeRunResult, bytes | None]]],
) -> tuple[CodeRunResult, bytes | None]:
    # Monty runs coroutine exports in separate tasks. They can outlive feed_run,
    # including when the program starts a call without awaiting its result.
    pending: set[asyncio.Task[Any]] = set()
    active: HostCallback | None = callback
    terminal: BaseException | None = None
    cleanup_failed = False

    def bind(name: str) -> Callable[..., Coroutine[Any, Any, JsonValue]]:
        async def invoke(**kwargs: Any) -> JsonValue:
            nonlocal active, terminal, cleanup_failed
            if active is None or program.done() or program.cancelling():
                raise RuntimeError("Monty callback has expired")
            try:
                arguments = _json_object.validate_python(kwargs)
            except ValidationError:
                raise TypeError("Tool arguments must be JSON values") from None

            task = asyncio.current_task()
            assert task is not None
            pending.add(task)
            try:
                return await active(name, arguments)
            except Exception:
                # Ordinary host errors are catchable by the program. Monty
                # also consumes exceptions from callbacks cancelled on exit.
                if task.cancelling():
                    cleanup_failed = True
                raise
            except BaseException as exc:
                # Monty would also deliver cancellation as a catchable error.
                # Stop the feed before returning control to the interpreter.
                if active is not None:
                    active = None
                    terminal = exc
                    program.cancel()
                    # Keep the response out of the guest until cleanup cancels this task.
                    await asyncio.Future[None]()
                elif not isinstance(exc, asyncio.CancelledError):
                    cleanup_failed = True
                raise
            finally:
                pending.remove(task)

        return invoke

    exports = {}
    for name in names:
        # Python normalizes identifiers and ExternalModule hides private attributes.
        if not _public_name(name) or name in exports:
            raise ValueError(f"Invalid or duplicate Monty tool name: {name!r}")
        exports[name] = bind(name)

    stubs = "from typing import Any as _Any\n" + "".join(
        f"async def {name}(**kwargs: _Any) -> _Any: ...\n" for name in exports
    )
    program = asyncio.create_task(execute(ExternalModule(exports, stubs=stubs)))
    try:
        result, snapshot = await program
    except asyncio.CancelledError:
        if terminal is not None:
            raise terminal from None
        raise
    finally:
        active = None
        # A terminal traceback can retain the host callback through its frames.
        terminal = None
        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    if snapshot is not None and cleanup_failed:
        return CodeRunResult("Monty callback cleanup failed. State unchanged.", 1), None
    return result, snapshot
