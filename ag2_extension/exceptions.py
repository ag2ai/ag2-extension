# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from typing import TYPE_CHECKING

from ag2.exceptions import missing_additional_dependency

if TYPE_CHECKING:
    from unittest.mock import Mock


def missing_optional_dependency(name: str, extra: str, error: ImportError) -> "Mock":
    """Return a placeholder that points users to the extension's install extra."""
    return missing_additional_dependency(name, f"ag2-extension[{extra}]", error)
