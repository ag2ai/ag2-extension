# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from importlib.util import find_spec
from pathlib import Path

import pytest

if find_spec("daytona") is None:
    pytest.skip("Daytona SDK is not installed", allow_module_level=True)

from dirty_equals import IsPartialDict

from tests._helpers import run_module, run_sdk_cases
from tests.daytona import sdk_env
from tests.daytona._helpers import DaytonaApi
from tests.daytona._helpers import api as api


@pytest.mark.asyncio
async def test_exit_deletes_a_sandbox_left_open(api: DaytonaApi) -> None:
    # Start the SDK directly so its import and the environment suite don't share one subprocess timeout.
    await asyncio.to_thread(
        run_module,
        "tests.daytona.daytona_environment",
        env={**sdk_env(), "DAYTONA_V2_API_URL": api.url, "DAYTONA_API_KEY": "ambient-key"},
    )
    assert api.credentials == ["Bearer ambient-key"]
    assert api.commands == [IsPartialDict({"shellCommand": "ls", "timeoutMs": 60000})]
    assert api.deletes == ["sbx_1"]


@pytest.mark.parametrize("suite", ["environment", "sandbox"])
def test_daytona_sdk(suite: str, tmp_path: Path) -> None:
    run_sdk_cases(tmp_path, Path(__file__).with_name(f"daytona_{suite}.py"), env=sdk_env())
