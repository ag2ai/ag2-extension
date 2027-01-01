# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import pytest

from tests._helpers import run_module


def test_torch_free_api_imports_and_probing_api_hints_install(tmp_path: Path) -> None:
    # Simulate a missing torch only in the child, even when running with all extras.
    (tmp_path / "torch.py").write_text("raise ModuleNotFoundError('No module named torch')\n", encoding="utf-8")
    run_module(__name__, env={"PYTHONPATH": str(tmp_path)})


if __name__ == "__main__":
    import ag2_extension.mi4afa as module

    conversation = module.Conversation(question="q", ground_truth="a", history=(module.Turn("A", "x"),))
    assert module.PromptTemplate().chunks(conversation)[1] == "0 - A: x"
    for name in ("ProbeAttributor", "ActivationExtractor", "LogisticProbe", "probe_failure_attribution"):
        with pytest.raises(
            ImportError, match=r'pip install "torch>=2.5,<3" "transformers>=4.57,<6" "safetensors>=0.4.3,<1"'
        ):
            getattr(module, name)()
