# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import subprocess
import sys
from pathlib import Path


def test_loom_without_client() -> None:
    # Import in a clean process so the optional dependency isn't already cached.
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-m", "tests.loom._without_loom"], cwd=root, capture_output=True, encoding="utf-8", timeout=40
    )
    assert result.returncode == 0, result.stdout + result.stderr
