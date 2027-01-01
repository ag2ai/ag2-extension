# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Per-server access to the v0 client bundled with Daytona SDK 2.x."""

from typing import TYPE_CHECKING

from daytona.v0 import AsyncSandbox, CreateSandboxFromImageParams, CreateSandboxFromSnapshotParams, Resources
from daytona.v0._async.daytona import AsyncDaytona
from daytona.v0.common.daytona import DaytonaConfig

if TYPE_CHECKING:
    from .environment import DaytonaResources


class SelfHostedClient:
    def __init__(self, *, api_url: str, api_key: str | None, target: str | None) -> None:
        # The root client's .v0 only reads a process-wide endpoint. Use the
        # bundled client directly so tenants never change each other's routing.
        self.api_url = api_url
        self._client = AsyncDaytona(DaytonaConfig(api_url=api_url, api_key=api_key, target=target))
        self.api_key = self._client._api_key

    async def create(
        self,
        *,
        image: str | None,
        snapshot: str | None,
        resources: "DaytonaResources | None",
        env: dict[str, str],
        timeout: int,
    ) -> AsyncSandbox:
        if image is None:
            # A v0 snapshot carries its own resource profile.
            params = CreateSandboxFromSnapshotParams(snapshot=snapshot, env_vars=env, auto_stop_interval=0)
            return await self._client.create(params, timeout=timeout)

        size = None
        if resources is not None:
            size = Resources(cpu=resources.cpu, memory=resources.memory, disk=resources.disk)
        image_params = CreateSandboxFromImageParams(image=image, resources=size, env_vars=env, auto_stop_interval=0)
        return await self._client.create(image_params, timeout=timeout)

    async def close(self) -> None:
        await self._client.close()  # type: ignore[no-untyped-call]
