# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Adapt Daytona SDK 2.x to AG2's sandbox protocol."""

import asyncio
import atexit
import inspect
import logging
import math
import shlex
import uuid
from collections.abc import Callable, Coroutine
from contextlib import closing, suppress
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from ag2.annotations import Variable
from ag2.tools.sandbox import ExecResult, SandboxBase
from daytona import (
    AsyncDaytona,
    DaytonaError,
    DaytonaInternalServerError,
    DaytonaNotFoundError,
    DaytonaRateLimitError,
    DaytonaTimeoutError,
)
from daytona.v0 import AsyncSandboxV0
from daytona.v2 import (
    AsyncSandbox,
    ImageBuilder,
    SandboxCreateConnectionError,
    SandboxCreateRequestTimeoutError,
    SandboxTerminalStateError,
)
from daytona.v2._transport import SyncTransport

from ._v0 import SelfHostedClient

logger = logging.getLogger(__name__)

# Give Daytona time to report a command timeout before the client gives up.
_GRACE = 10

# Daytona keeps an image in one narrow region. The two shared v0 targets are
# too broad for that, but a sandbox in `us` or `eu` can use these images.
_IMAGE_REGIONS = {"us": "us-east", "eu": "eu-central"}


class DaytonaSandbox(SandboxBase):
    """Sandbox backed by Daytona v2 or a self-hosted v0 server.

    All shaping parameters are concrete values — :class:`Variable`
    resolution lives on :class:`DaytonaEnvironment`.

    Lifecycle: the sandbox is created on ``__aenter__`` and torn down
    on ``__aexit__`` / :meth:`aclose`. Lazy creation on first call is
    retained as a safety net. A failed, timed-out or cancelled create deletes
    the sandbox once its ID is known. A failed delete is retried by the next
    create, :meth:`aclose` and at exit. Only v2 can recover a lost create
    response by replaying the request and use ``lifecycle_policy`` as a backstop.

    Use one instance from one event loop: the SDK's client is bound to it.

    Args:
        client: Client the sandbox is created with. Closed by :meth:`aclose`.
        params: Keyword arguments for the SDK's ``v2.create``, such as
            ``env``, ``resources``, ``region`` and ``lifecycle_policy``. The
            adapter reserves ``image``, ``idempotency_key``, ``wait_seconds``
            and ``create_timeout_seconds``; use ``image`` and ``create_timeout``
            on this constructor instead.
        image: Name or ID of an image in the Daytona project, or an
            ``ImageBuilder`` to import or build first. ``None`` uses
            Daytona's default image.
        timeout: Default per-command timeout in seconds.
        create_timeout: Seconds a new sandbox has to start, including its
            image and its wait for free capacity.
        workdir: Sandbox-side directory for uploaded files.
        api_key: Optional key for cleanup at exit. Defaults to the key
            resolved by the SDK client.
    """

    def __init__(
        self,
        *,
        client: AsyncDaytona | SelfHostedClient,
        params: dict[str, Any],
        image: str | ImageBuilder | None = None,
        timeout: int = 60,
        create_timeout: int = 300,
        workdir: str = "/workspace",
        api_key: str | None = None,  # pragma: allowlist secret
    ) -> None:
        for name, value in (("client", client), ("params", params), ("image", image)):
            if isinstance(value, Variable):
                raise TypeError(
                    f"DaytonaSandbox.{name} must be a concrete value; got Variable. "
                    "Wrap with DaytonaEnvironment to resolve Variables from a Context."
                )

        for name in ("image", "idempotency_key", "wait_seconds", "create_timeout_seconds"):
            if name in params:
                raise ValueError(f"`{name}` is managed by DaytonaSandbox and cannot be passed in `params`.")

        if timeout < 1:
            raise ValueError("`timeout` must be >= 1 second.")
        if create_timeout < 1:
            raise ValueError("`create_timeout` must be >= 1 second.")

        self._client: AsyncDaytona | SelfHostedClient | None = client
        self._params = params.copy()
        self._image = image
        self._default_timeout = timeout
        self._create_timeout = create_timeout
        self._workdir = PurePosixPath(workdir)
        self._api_key = api_key
        self._sandbox: AsyncSandbox | AsyncSandboxV0 | None = None
        # Set as soon as Daytona names the sandbox, so cleanup can reach one
        # that never started; `_sandbox` is set only once it is ready.
        self._sandbox_id: str | None = None
        # The create request, until its outcome is known.
        self._request: Callable[..., Coroutine[Any, Any, AsyncSandbox]] | None = None
        # See DockerSandbox for the cross-loop rationale. Daytona's create is
        # async (can't be pushed to a worker thread cleanly), so we keep a
        # per-loop asyncio.Lock that only guards the one-time creation; once
        # the sandbox exists, callers short-circuit before ever touching it.
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._closed = False

    @property
    def workdir(self) -> PurePosixPath:
        return self._workdir

    @property
    def host_workdir(self) -> Path | None:
        return None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def sandbox_id(self) -> str | None:
        """ID of the Daytona sandbox this object still owns, or ``None`` once it is deleted."""
        return self._sandbox_id

    def _creation_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def __aenter__(self) -> "DaytonaSandbox":
        await self._ensure_sandbox()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def __deepcopy__(self, memo: dict) -> "DaytonaSandbox":  # type: ignore[type-arg]
        # A live cloud-sandbox handle holding loop-bound async state — not
        # deepcopy-able and not meaningfully duplicable. Sharing on copy is the
        # only sane semantics (lets a bare DaytonaSandbox be attached to a tool).
        return self

    async def exec(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> ExecResult:
        if not argv:
            return ExecResult(output="", exit_code=2)

        sandbox = await self._ensure_sandbox()
        exec_timeout = timeout if timeout is not None else self._default_timeout
        try:
            if not isinstance(sandbox, AsyncSandbox):
                response = await sandbox.process.exec(shlex.join(argv), env=env, timeout=math.ceil(exec_timeout))
                return ExecResult(output=response.result or "", exit_code=response.exit_code or 0)
            result = await sandbox.exec(
                shlex.join(argv),
                env=env,
                execution_timeout=exec_timeout,  # Daytona kills the command
                timeout=exec_timeout + _GRACE,  # the client stops waiting for it
            )
        except DaytonaTimeoutError as e:
            return ExecResult(output=f"Execution timed out: {e}", exit_code=124)
        except DaytonaRateLimitError as e:
            return ExecResult(output=f"Daytona rate limit exceeded: {e}", exit_code=1)
        except DaytonaError as e:
            if await self._close_if_gone(sandbox):
                return ExecResult(
                    output="The Daytona sandbox and its files are gone: its lifetime ended, or it was deleted. "
                    f"The next call starts a new sandbox. ({e})",
                    exit_code=1,
                )
            return ExecResult(output=f"Daytona error: {e}", exit_code=1)

        if result.reason == "timed_out":
            note = f"Execution timed out after {exec_timeout}s"
            return ExecResult(output=_annotate(result.output, note), exit_code=124)
        if result.exit_code is None:
            note = f"Daytona error: command {result.reason}"
            return ExecResult(output=_annotate(result.output, note), exit_code=1)
        return ExecResult(output=result.output, exit_code=result.exit_code)

    async def put_file(self, path: PurePosixPath, content: bytes) -> None:
        if path.is_absolute():
            raise ValueError(f"Absolute paths are not allowed in put_file/get_file: {path}")
        sandbox = await self._ensure_sandbox()
        try:
            target = str(self._workdir / path)
            if isinstance(sandbox, AsyncSandbox):
                await sandbox.fs.write_bytes(target, content)
            else:
                await sandbox.fs.upload_file(content, target)
        except DaytonaError:
            await self._close_if_gone(sandbox)
            raise

    async def remove_file(self, path: PurePosixPath) -> None:
        if path.is_absolute():
            raise ValueError(f"Absolute paths are not allowed in remove_file: {path}")
        sandbox = await self._ensure_sandbox()
        try:
            target = str(self._workdir / path)
            if isinstance(sandbox, AsyncSandbox):
                await sandbox.fs.remove(target)
            else:
                await sandbox.fs.delete_file(target)
        except DaytonaError as e:
            # Missing files are harmless, but a missing sandbox invalidates the cache.
            if await self._close_if_gone(sandbox) or not isinstance(e, DaytonaNotFoundError):
                raise

    async def _close_if_gone(self, sandbox: AsyncSandbox | AsyncSandboxV0) -> bool:
        """Close this object if Daytona no longer runs ``sandbox``, so that
        :class:`DaytonaEnvironment` replaces it. Returns whether it did."""
        try:
            await sandbox.refresh_data()
        except DaytonaNotFoundError:
            pass
        except DaytonaError:
            return False
        else:
            if sandbox.state not in ("destroying", "destroyed", "error"):
                return False
        await self.aclose()
        return True

    async def _ensure_sandbox(self) -> AsyncSandbox | AsyncSandboxV0:
        if self._closed:
            raise RuntimeError("DaytonaSandbox has been closed.")
        if self._sandbox is not None:
            return self._sandbox
        async with self._creation_lock():
            if self._closed:
                raise RuntimeError("DaytonaSandbox has been closed.")
            if self._sandbox is not None:
                return self._sandbox
            # A sandbox left behind by a failed create must be gone before a new one exists.
            if self._sandbox_id is not None and not await self._delete():
                raise RuntimeError(f"Daytona sandbox {self._sandbox_id} failed to start and could not be deleted.")
            deadline = asyncio.get_running_loop().time() + self._create_timeout
            try:
                async with asyncio.timeout_at(deadline):
                    sandbox = await self._create(deadline)
            except BaseException as exc:
                # Finish the cleanup under the lock, even if this task is cancelled meanwhile.
                cleanup = asyncio.ensure_future(self._delete())
                cancelled: asyncio.CancelledError | None = None
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError as e:
                        cancelled = e
                if cancelled is not None:
                    raise cancelled
                if isinstance(exc, TimeoutError):
                    raise DaytonaTimeoutError(
                        f"Daytona sandbox creation timed out after {self._create_timeout}s"
                    ) from exc
                raise
            logger.info("Daytona sandbox created (id=%s)", sandbox.id)
            self._sandbox = sandbox
            return sandbox

    async def _create(self, deadline: float) -> AsyncSandbox | AsyncSandboxV0:
        assert self._client is not None
        if isinstance(self._client, SelfHostedClient):
            assert not isinstance(self._image, ImageBuilder)
            hosted = await self._client.create(
                image=self._image, timeout=_seconds_until(deadline), on_created=self._own, **self._params
            )
            await hosted.wait_for_sandbox_start(timeout=_seconds_until(deadline))
            return hosted
        if self._request is None:
            image = self._image
            if isinstance(image, ImageBuilder):
                image = await self._build_image(image, deadline)
            remaining = _seconds_until(deadline)
            self._request = partial(
                self._client.v2.create,
                image,
                **self._params,
                idempotency_key=uuid.uuid4().hex,
                # Without this, a create that finds no free capacity stays
                # queued for up to a day and then starts, unused and billed.
                create_timeout_seconds=remaining,
            )
        else:
            remaining = _seconds_until(deadline)
        sandbox = await self._send_request(wait_seconds=remaining)
        if sandbox.state != "started":
            await sandbox.wait(until="started", timeout=_seconds_until(deadline))
        return sandbox

    async def _send_request(self, *, wait_seconds: int) -> AsyncSandbox:
        """Send the create request. Daytona answers a repeated one, which has
        the same idempotency key, with the sandbox that the first one made."""
        assert self._request is not None
        try:
            sandbox = await self._request(wait_seconds=wait_seconds)
        except SandboxTerminalStateError as e:
            self._own(e.sandbox_id)
            raise
        except (SandboxCreateRequestTimeoutError, SandboxCreateConnectionError, DaytonaInternalServerError):
            raise  # Daytona may have made a sandbox: `_request` stays, to find it
        except DaytonaError:
            self._request = None  # refused
            raise
        self._own(sandbox.id)
        return sandbox

    async def _build_image(self, builder: ImageBuilder, deadline: float) -> str:
        """Import or build an image. Daytona reuses one it already has.

        A step of its own, so that an interrupted create can be repeated as is.
        """
        assert isinstance(self._client, AsyncDaytona)
        images = self._client.v2.images
        options: dict[str, Any] = {"create_timeout_seconds": _seconds_until(deadline)}
        if region := self._params.get("region"):
            region = _IMAGE_REGIONS.get(region, region)
            # SDK 2.22 deprecated `region` in favour of `builder_sandbox`.
            if "builder_sandbox" in inspect.signature(images.build).parameters:
                options["builder_sandbox"] = {"region": region}
            else:
                options["region"] = region
        image = await images.build(builder, **options)
        image = await images.get(image.id, wait="ready", timeout=_seconds_until(deadline))
        if image.status != "ready":
            raise DaytonaError(f"Daytona could not prepare image {image.id}: {image.error or image.status}")
        return image.id

    def _own(self, sandbox_id: str) -> None:
        self._request = None
        self._sandbox_id = sandbox_id
        # Capture the endpoint and credentials used by the actual client, not
        # the process environment at construction or interpreter shutdown.
        assert self._client is not None
        if isinstance(self._client, SelfHostedClient):
            url, key = self._client.api_url + "/sandbox", self._client.api_key
        else:
            v2 = self._client.v2
            url, key = v2._api_url + "/sandboxes", v2._api_key
        atexit.register(self._atexit_close, url, self._api_key or key)

    async def _delete(self) -> bool:
        """Delete the sandbox this object owns, ready or not. Returns whether none is left."""
        if self._request is not None:
            # An interrupted create: find out whether it made a sandbox.
            with suppress(Exception):
                await self._send_request(wait_seconds=0)
            if self._request is not None:
                logger.warning("Could not check whether an interrupted create left a Daytona sandbox behind")
                return False
        if self._sandbox_id is not None:
            assert self._client is not None
            try:
                if isinstance(self._client, SelfHostedClient):
                    await self._client.delete(self._sandbox_id)
                else:
                    await self._client.v2.delete(self._sandbox_id)
            except DaytonaNotFoundError:
                pass
            except Exception as e:
                logger.warning("Could not delete Daytona sandbox %s: %s", self._sandbox_id, e)
                return False
        self._sandbox = None
        self._sandbox_id = None
        atexit.unregister(self._atexit_close)
        return True

    async def aclose(self) -> None:
        """Delete the sandbox and release the client. Safe to call repeatedly.

        Waits for a create in progress on the same event loop, so that sandbox
        is deleted too. If a delete fails, a later call retries it.
        """
        self._closed = True
        async with self._creation_lock():
            if self._client is None or not await self._delete():
                return
            try:
                await self._client.close()
            except Exception as e:
                logger.debug("Suppressed exception during client close: %s", e)
            self._client = None

    def _atexit_close(self, delete_url: str, api_key: str | None) -> None:
        if self._sandbox_id is None:
            return
        # The high-level v2 clients refuse requests during interpreter shutdown,
        # including the synchronous facade. The SDK's blocking transport needs no threads.
        try:
            if api_key:
                with closing(SyncTransport(delete_url, api_key.strip(), request_timeout=10)) as transport:
                    transport.delete(f"/{quote(self._sandbox_id, safe='')}")
        except Exception as e:
            logger.debug("Suppressed exception during atexit sandbox cleanup: %s", e)
        if isinstance(self._client, SelfHostedClient):
            with suppress(Exception):
                asyncio.run(self._client.close())


def _seconds_until(deadline: float) -> int:
    seconds = math.ceil(deadline - asyncio.get_running_loop().time())
    if seconds <= 0:
        raise DaytonaTimeoutError("Daytona sandbox creation timed out")
    return seconds


def _annotate(output: str, note: str) -> str:
    return f"{output.rstrip()}\n{note}" if output else note
