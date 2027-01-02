# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""boxd sandbox extension for AG2.

Maintained by boxd.
"""

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import BoxdEnvironment, BoxdResources
except ImportError as e:
    BoxdEnvironment = missing_optional_dependency("BoxdEnvironment", "boxd", e)  # type: ignore[misc]
    BoxdResources = missing_optional_dependency("BoxdResources", "boxd", e)  # type: ignore[misc]

__all__ = (
    "BoxdEnvironment",
    "BoxdResources",
)
