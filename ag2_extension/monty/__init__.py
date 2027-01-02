# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import MontyEnvironment, MontyMount
except ImportError as e:
    MontyEnvironment = missing_optional_dependency("MontyEnvironment", "monty", e)  # type: ignore[misc]
    MontyMount = missing_optional_dependency("MontyMount", "monty", e)  # type: ignore[misc]

__all__ = (
    "MontyEnvironment",
    "MontyMount",
)
