# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import importlib
import sys

import pytest

from tests._helpers import run_module


def test_torch_free_api_imports_and_probing_api_hints_install() -> None:
    run_module(__name__)


if __name__ == "__main__":
    sys.modules["torch"] = None  # type: ignore[assignment]

    module = importlib.import_module("ag2_extension.mi4afa")

    conversation = module.Conversation(question="q", ground_truth="a", history=(module.Turn("A", "x"),))
    assert module.PromptTemplate().chunks(conversation)[1] == "0 - A: x"
    for name in (
        "ActivationExtractor",
        "ConversationActivations",
        "Example",
        "LogisticProbe",
        "ProbeAttributor",
        "probe_failure_attribution",
    ):
        with pytest.raises(ImportError) as error:
            getattr(module, name)()
        assert 'pip install "ag2-extension[mi4afa]"' in str(error.value)
