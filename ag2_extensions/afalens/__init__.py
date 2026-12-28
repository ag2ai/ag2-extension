# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""AFALens: training-free failure localization and error classification.

Use :class:`AFALensAttributor` on a recorded conversation or pass
:func:`afalens_failure_attribution` to an ``ag2.eval`` suite.

Maintainers: Liang Wu (@wuliang211) and Xinrui He (@Xinrui17)
"""

from ag2.exceptions import missing_additional_dependency

from .prompt import PromptTemplate
from .readout import localize
from .scorer import afalens_failure_attribution
from .trace import TraceConversation, conversation_from_trace
from .types import Conversation, Diagnosis, ErrorMode, Event, Localization, ModeScore, StageUsage

try:
    from .attributor import AFALensAttributor
except ImportError as e:
    AFALensAttributor = missing_additional_dependency(  # type: ignore[misc]
        "AFALensAttributor", 'torch>=2.5,<3" "transformers>=4.57,<6', e
    )

__all__ = (
    "AFALensAttributor",
    "Conversation",
    "Diagnosis",
    "ErrorMode",
    "Event",
    "Localization",
    "ModeScore",
    "PromptTemplate",
    "StageUsage",
    "TraceConversation",
    "afalens_failure_attribution",
    "conversation_from_trace",
    "localize",
)
