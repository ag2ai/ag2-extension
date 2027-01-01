# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from ag2_extension.exceptions import missing_optional_dependency

try:
    from .environment import DockerEnvironment
except ImportError as e:
    DockerEnvironment = missing_optional_dependency("DockerEnvironment", "docker", e)  # type: ignore[misc]

__all__ = ("DockerEnvironment",)
