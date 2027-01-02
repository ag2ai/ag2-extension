# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""E2B Sandbox extension for AG2.

Runs agent shell commands and code in E2B cloud sandboxes through
:class:`E2BEnvironment`, a backend for :class:`~ag2.tools.SandboxShellTool`
and :class:`~ag2.tools.SandboxCodeTool`.

Maintained by @OndrejDrapalik and E2B.
"""

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import E2BEnvironment
except ImportError as e:
    E2BEnvironment = missing_optional_dependency("E2BEnvironment", "e2b", e)  # type: ignore[misc]

__all__ = ("E2BEnvironment",)
