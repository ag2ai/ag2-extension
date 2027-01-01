# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import DaytonaEnvironment, DaytonaResources
except ImportError as e:
    DaytonaEnvironment = missing_optional_dependency("DaytonaEnvironment", "daytona", e)  # type: ignore[misc]
    DaytonaResources = missing_optional_dependency("DaytonaResources", "daytona", e)  # type: ignore[misc]

__all__ = (
    "DaytonaEnvironment",
    "DaytonaResources",
)
