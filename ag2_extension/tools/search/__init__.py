# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .exa import ExaToolkit
except ImportError as e:
    ExaToolkit = missing_optional_dependency("ExaToolkit", "exa", e)  # type: ignore[misc]

try:
    from .firecrawl import FirecrawlToolkit
except ImportError as e:
    FirecrawlToolkit = missing_optional_dependency("FirecrawlToolkit", "firecrawl", e)  # type: ignore[misc]

try:
    from .tinyfish import TinyFishSearchToolkit
except ImportError as e:
    TinyFishSearchToolkit = missing_optional_dependency("TinyFishSearchToolkit", "tinyfish", e)  # type: ignore[misc]

from .glasser import GlasserResult, GlasserToolkit
from .keenable import KeenableSearchToolkit
from .serply import SerplySearchToolkit
from .xquik import XquikSearchToolkit

__all__ = (
    "ExaToolkit",
    "FirecrawlToolkit",
    "GlasserResult",
    "GlasserToolkit",
    "KeenableSearchToolkit",
    "SerplySearchToolkit",
    "TinyFishSearchToolkit",
    "XquikSearchToolkit",
)
