# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from ag2.exceptions import missing_optional_dependency

try:
    from .toolkit import WebzioNewsSearchToolkit
except ImportError as e:
    WebzioNewsSearchToolkit = missing_optional_dependency("WebzioNewsSearchToolkit", "mcp", e)  # type: ignore[misc]

__all__ = ("WebzioNewsSearchToolkit",)