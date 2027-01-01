# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Read v0 sandbox responses before the generated client validates them."""

from typing import TYPE_CHECKING, Any

from daytona.v0.common.errors import DaytonaError
from daytona_api_client_async import Sandbox, SandboxApi
from daytona_api_client_async.exceptions import ApiException
from pydantic import StrictBool

if TYPE_CHECKING:
    from collections.abc import Callable

    from daytona_api_client_async import CreateSandbox
    from daytona_api_client_async.rest import RESTResponseType


class _PreKvmSandbox(Sandbox):
    # v0.189 omits kvm. The SDK's from_dict passes None for absent keys.
    kvm: StrictBool | None = None  # type: ignore[assignment]


async def _raise_for_status(response: "RESTResponseType") -> None:
    if not 200 <= response.status < 300:
        raise ApiException.from_response(http_resp=response, body=await response.text(), data=None)


async def _read_sandbox(response: "RESTResponseType", on_created: "Callable[[str], None] | None" = None) -> Sandbox:
    async with response:
        await _raise_for_status(response)
        data: object = await response.json()
        if not isinstance(data, dict):
            raise DaytonaError("Missing sandbox in Daytona response")
        sandbox_id = data.get("id")
        if not isinstance(sandbox_id, str) or not sandbox_id:
            raise DaytonaError("Missing sandbox ID in Daytona response")
        # A successful POST already allocated a sandbox. Keep its ID even
        # if another field fails validation or the caller cancels startup.
        if on_created is not None:
            on_created(sandbox_id)

    # An explicit null or non-boolean still goes through the original validator.
    model = Sandbox if "kvm" in data else _PreKvmSandbox
    sandbox = model.from_dict(data)
    assert sandbox is not None  # from_dict returns None only for a null input.
    return sandbox


class SelfHostedSandboxApi(SandboxApi):
    async def create(self, request: "CreateSandbox", *, timeout: int, on_created: "Callable[[str], None]") -> Sandbox:
        response = await self.create_sandbox_without_preload_content(request, _request_timeout=float(timeout))
        return await _read_sandbox(response, on_created)

    async def get_sandbox(self, sandbox_id_or_name: str, *args: Any, **kwargs: Any) -> Sandbox:
        """AsyncSandbox uses this SDK method for startup polling and refresh."""
        response = await self.get_sandbox_without_preload_content(sandbox_id_or_name, *args, **kwargs)
        return await _read_sandbox(response)

    async def delete(self, sandbox_id: str) -> None:
        # An accepted DELETE needs no sandbox model and may have no body at all.
        response = await self.delete_sandbox_without_preload_content(sandbox_id, _request_timeout=60.0)
        async with response:
            await _raise_for_status(response)
