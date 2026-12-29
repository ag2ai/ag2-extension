# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from typing import TYPE_CHECKING

from ag2 import testing

if not TYPE_CHECKING and hasattr(testing, "Gate"):
    Gate = testing.Gate
else:
    # AG2 1.4.4 predates testing.Gate.
    class Gate:
        def __init__(self) -> None:
            self.entered = False
            self.cancelled = False
            self._running = 0
            self._entered = asyncio.Event()
            self._released = asyncio.Event()

        async def pause(self) -> None:
            if self._released.is_set():
                return
            self.entered = True
            self._running += 1
            self._entered.set()
            try:
                await self._released.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
            finally:
                self._running -= 1

        async def wait_until_running(self, count: int = 1) -> None:
            async with asyncio.timeout(5):
                while self._running < count:
                    self._entered.clear()
                    await self._entered.wait()

        def release(self) -> None:
            self._released.set()
