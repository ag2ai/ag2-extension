# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Tenki Sandbox extension for AG2.

Maintained by @camcalaquian and Tenki.
"""

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import TenkiEnvironment, TenkiResources
except ImportError as e:
    TenkiEnvironment = missing_optional_dependency("TenkiEnvironment", "tenki", e)  # type: ignore[misc]
    TenkiResources = missing_optional_dependency("TenkiResources", "tenki", e)  # type: ignore[misc]

__all__ = (
    "TenkiEnvironment",
    "TenkiResources",
)
