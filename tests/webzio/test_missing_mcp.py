# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import subprocess
import sys


def test_webzio_without_mcp() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
sys.modules["mcp"] = None

from ag2_extensions.webzio import WebzioNewsSearchToolkit

try:
    WebzioNewsSearchToolkit()
except ImportError as exc:
    assert 'pip install "ag2[mcp]"' in str(exc)
else:
    raise AssertionError("Expected an installation hint")
""",
        ],
        check=True,
    )