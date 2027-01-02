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

_arguments = TypeAdapter(dict[str, JsonValue], config=ConfigDict(strict=True, allow_inf_nan=False))


async def dump_state(session: AsyncMontySession, previous: bytes) -> bytes | None:
    # Serialize in Monty before a method can be converted to a display string.
    # A shared object can expand into many independent copies. Check that the
    # restored tree also fits alongside the next round-trip check in this worker.
    step = await session.feed_start(
        """import json as _json
_encoded = _json.dumps(state, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
_restored = _json.loads(_encoded)
_valid = _restored == state
state = _restored
_encoded if _valid and (_encoded == _previous or _json.loads(_encoded.encode()) == state) else None""",
        inputs={"_previous": previous.decode()},
        skip_type_check=True,
        print_callback=CollectString(max_bytes=1),
    )
    if not isinstance(step, MontyComplete):
        return None
    encoded = step.output
    # Only the object form of JSON is a valid state dictionary.
    return encoded.encode("utf-8") if isinstance(encoded, str) and encoded.startswith("{") else None


async def run_with_tools(
    names: Sequence[str],
    callback: HostCallback,
    execute: Callable[[ExternalModule, Callable[[], bool]], Coroutine[Any, Any, tuple[CodeRunResult, bytes | None]]],
) -> tuple[CodeRunResult, bytes | None]:
    # Monty runs coroutine exports in separate tasks. They can outlive feed_run,
    # including when the program starts a call without awaiting its result.
    pending: set[asyncio.Task[Any]] = set()
    active: HostCallback | None = callback
    terminal: BaseException | None = None

    def bind(name: str) -> Callable[..., Coroutine[Any, Any, JsonValue]]:
        async def invoke(**kwargs: Any) -> JsonValue:
            nonlocal active, terminal
            if active is None or program.done() or program.cancelling():
                raise RuntimeError("Monty callback has expired")
            try:
                arguments = _arguments.validate_python(kwargs)
            except ValidationError:
                raise TypeError("Tool arguments must be JSON values") from None

            task = asyncio.current_task()
            assert task is not None
            pending.add(task)
            try:
                return await active(name, arguments)
            except Exception:
                # Ordinary host errors are catchable by the program.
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
                raise
            finally:
                pending.remove(task)

        return invoke

    def finish() -> bool:
        # Freeze the binding as soon as the guest returns. A late host failure
        # can otherwise disappear from pending during state serialization.
        nonlocal active
        active = None
        return not pending

    exports = {}
    for name in names:
        # Python normalizes identifiers and ExternalModule hides private attributes.
        if (
            not name.isidentifier()
            or not is_normalized("NFKC", name)
            or iskeyword(name)
            or name.startswith("_")
            or name in exports
        ):
            raise ValueError(f"Invalid or duplicate Monty tool name: {name!r}")
        exports[name] = bind(name)

    stubs = "from typing import Any as _Any\n" + "".join(
        f"async def {name}(**kwargs: _Any) -> _Any: ...\n" for name in exports
    )
    program = asyncio.create_task(execute(ExternalModule(exports, stubs=stubs), finish))
    try:
        return await program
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
