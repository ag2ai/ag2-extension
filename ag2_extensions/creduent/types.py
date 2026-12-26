# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
# SPDX-License-Identifier: Apache-2.0

"""Data types for Creduent cryptographic agent identity verification middleware."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class VerificationMode(str, Enum):
    """How the middleware handles verification failures."""

    ENFORCE = "enforce"
    ADVISORY = "advisory"


@dataclass
class CreduentDecision:
    """Record of a single Creduent identity verification evaluation."""

    valid: bool
    action: str
    mode: str
    agent_name: str
    tool_name: str
    agent_uri: str | None = None
    error: str | None = None
    evaluation_time_ms: float = 0.0
    cached: bool = False
    details: dict[str, Any] = field(default_factory=dict)
