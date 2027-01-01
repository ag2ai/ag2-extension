# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import sys

import pytest

from tests._helpers import run_module


def test_lightweight_api_imports_without_torch_and_model_api_has_install_hint() -> None:
    run_module(__name__)


if __name__ == "__main__":
    sys.modules["torch"] = None  # type: ignore[assignment]

    from ag2_extension.afalens import AFALensAttributor, Conversation, Event, localize

    conversation = Conversation.sequential("task", [Event("A", "x")])
    assert localize(conversation, [1], [0]).agent == "A"
    with pytest.raises(ImportError) as exc:
        AFALensAttributor(None, None, ())
    assert 'pip install "ag2-extension[afalens]"' in str(exc.value)
