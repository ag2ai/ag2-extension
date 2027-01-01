# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Manage a self-hosted sandbox with the v0 client bundled with Daytona SDK 2.x."""

from typing import TYPE_CHECKING

from daytona.v0 import AsyncSandbox, Image
from daytona.v0._async.daytona import AsyncDaytona
from daytona.v0._utils.errors import intercept_errors
from daytona.v0.common.daytona import CODE_TOOLBOX_LANGUAGE_LABEL, DaytonaConfig
from daytona.v0.internal.event_subscription_manager import AsyncEventSubscriptionManager
from daytona_api_client_async import CreateBuildInfo, CreateSandbox

from ._v0_compat import SelfHostedSandboxApi

if TYPE_CHECKING:
    from collections.abc import Callable

    from .environment import DaytonaResources


class SelfHostedClient:
    def __init__(self, *, api_url: str, api_key: str | None, target: str | None) -> None:
        # The root client's .v0 takes its endpoint from the process environment.
        # Give each server its own SDK client, including its auth and HTTP session.
        self.api_url = api_url
        self._sdk = AsyncDaytona(DaytonaConfig(api_url=api_url, api_key=api_key, target=target))
        self.api_key = self._sdk._api_key
        self._api = SelfHostedSandboxApi(self._sdk._api_client)

    @intercept_errors(message_prefix="Failed to create sandbox: ")
    async def create(
        self,
        *,
        image: str | None,
        snapshot: str | None,
        resources: "DaytonaResources | None",
        env: dict[str, str],
        timeout: int,
        on_created: "Callable[[str], None]",
    ) -> AsyncSandbox:
        request = CreateSandbox(
            snapshot=snapshot,
            target=self._sdk._target,
            env=env,
            labels={CODE_TOOLBOX_LANGUAGE_LABEL: "python"},
            auto_stop_interval=0,
        )
        if image is not None:
            request.build_info = CreateBuildInfo(dockerfile_content=Image.base(image).dockerfile())
            if resources is not None:
                request.cpu, request.memory, request.disk = resources.cpu, resources.memory, resources.disk

        sandbox = await self._api.create(request, timeout=timeout, on_created=on_created)
        if not sandbox.toolbox_proxy_url:
            sandbox.toolbox_proxy_url = (await self._api.get_toolbox_proxy_url(sandbox.id)).url
        # Poll through the same API rather than leaving a WebSocket task bound
        # to a loop that may already be gone when the interpreter exits.
        return AsyncSandbox(
            sandbox, self._sdk._toolbox_api_client, self._api, "python", AsyncEventSubscriptionManager(None)
        )

    @intercept_errors(message_prefix="Failed to delete sandbox: ")
    async def delete(self, sandbox_id: str) -> None:
        await self._api.delete(sandbox_id)

    async def close(self) -> None:
        await self._sdk.close()  # type: ignore[no-untyped-call]
