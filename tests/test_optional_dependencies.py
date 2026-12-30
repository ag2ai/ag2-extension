# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import sys
from importlib import import_module

import pytest

from tests._helpers import run_module


def test_standalone_imports_without_sdks() -> None:
    # Start clean even when the SDK suites have already imported these packages.
    run_module(__name__)


if __name__ == "__main__":
    for module in (
        "ag2.extensions",
        "daytona",
        "docker",
        "nlip_sdk",
        "nlip_server",
        "sprites",
        "exa_py",
        "firecrawl",
        "tinyfish",
    ):
        sys.modules[module] = None  # type: ignore[assignment]  # Force ModuleNotFoundError on import.

    for path, name, extra in (
        ("daytona", "DaytonaEnvironment", "daytona"),
        ("daytona", "DaytonaResources", "daytona"),
        ("docker", "DockerEnvironment", "docker"),
        ("nlip", "NlipConfig", "nlip"),
        ("nlip", "NlipServer", "nlip"),
        ("sprites", "SpritesEnvironment", "sprites"),
        ("sprites", "SpritesSandbox", "sprites"),
        ("tools.search", "ExaToolkit", "exa"),
        ("tools.search", "FirecrawlToolkit", "firecrawl"),
        ("tools.search", "TinyFishSearchToolkit", "tinyfish"),
    ):
        export = getattr(import_module(f"ag2_extension.{path}"), name)
        with pytest.raises(ImportError) as error:
            export()
        assert f'pip install "ag2-extension[{extra}]"' in str(error.value)

    from ag2_extension.tools.search import KeenableSearchToolkit

    KeenableSearchToolkit()
