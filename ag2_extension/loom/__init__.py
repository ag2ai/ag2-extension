# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""ClickHouse Loom memory extension for AG2.

Gives an agent a search tool and a save tool over a self-hosted Loom server,
plus an assembly policy that adds the memories matching the latest user
message to the prompt. Calls go through the ``clickhouse-loom`` client
(``memory.search`` and ``memory.set``).

Maintainer: zlareb1
Docs: https://github.com/ag2ai/ag2-extension/tree/main/ag2_extension/loom
"""

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .memory import (
        LoomMemory,
        LoomMemoryHit,
        LoomMemoryToolkit,
        LoomRecallPolicy,
        LoomSaveResponse,
        LoomSearchResponse,
    )
except ImportError as e:
    LoomMemory = missing_optional_dependency("LoomMemory", "loom", e)  # type: ignore[misc]
    LoomMemoryHit = missing_optional_dependency("LoomMemoryHit", "loom", e)  # type: ignore[misc]
    LoomMemoryToolkit = missing_optional_dependency("LoomMemoryToolkit", "loom", e)  # type: ignore[misc]
    LoomRecallPolicy = missing_optional_dependency("LoomRecallPolicy", "loom", e)  # type: ignore[misc]
    LoomSaveResponse = missing_optional_dependency("LoomSaveResponse", "loom", e)  # type: ignore[misc]
    LoomSearchResponse = missing_optional_dependency("LoomSearchResponse", "loom", e)  # type: ignore[misc]

__all__ = (
    "LoomMemory",
    "LoomMemoryHit",
    "LoomMemoryToolkit",
    "LoomRecallPolicy",
    "LoomSaveResponse",
    "LoomSearchResponse",
)
