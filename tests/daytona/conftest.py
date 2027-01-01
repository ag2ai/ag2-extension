# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import os
from collections.abc import AsyncGenerator
from urllib.request import getproxies, proxy_bypass

import httpx
import pytest
import pytest_asyncio
import respx
from aiohttp.test_utils import TestClient, TestServer

from tests.daytona._helpers import DaytonaApi, self_hosted


@pytest_asyncio.fixture
async def local() -> AsyncGenerator[DaytonaApi]:
    # The v0 SDK uses aiohttp with trust_env=True, even for numeric loopback addresses.
    if getproxies().get("http") and not proxy_bypass("127.0.0.1"):
        pytest.skip("Set NO_PROXY=127.0.0.1 to run the self-hosted SDK tests without an HTTP proxy")
    async with self_hosted() as server:
        yield server


@pytest_asyncio.fixture
async def api() -> AsyncGenerator[DaytonaApi]:
    daytona = DaytonaApi()
    async with TestClient(TestServer(daytona.app(), host="127.0.0.1")) as client:
        daytona.url = str(client.make_url("")).rstrip("/")

        # v2 only accepts an endpoint via the process environment. Forward the
        # SDK's HTTP requests to loopback without inheriting its host or proxy.
        prefix = httpx.URL(os.getenv("DAYTONA_V2_API_URL", "").strip()).raw_path.rstrip(b"/")

        async def to_server(request: httpx.Request) -> httpx.Response:
            path = request.url.raw_path
            if request.url.host != client.host or request.url.port != client.port:
                path = path.removeprefix(prefix)
            headers = {
                k: v for k, v in request.headers.items() if k in ("authorization", "content-type", "idempotency-key")
            }
            async with client.request(
                request.method, path.decode("ascii"), headers=headers, data=request.content, allow_redirects=False
            ) as response:
                return httpx.Response(response.status, headers=response.headers, content=await response.read())

        with respx.mock(assert_all_called=False) as router:
            router.route().mock(side_effect=to_server)
            try:
                yield daytona
            finally:
                for gate in (daytona.build_gate, daytona.create_gate, daytona.delete_gate, daytona.exec_gate):
                    if gate:
                        gate.release()
