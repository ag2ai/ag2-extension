# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Configure reusable Daytona Cloud or self-hosted sandboxes for AG2 tools."""

import threading
from collections.abc import AsyncGenerator, Hashable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ag2.annotations import Variable
from ag2.tools.builtin._resolve import resolve_variable
from daytona import DEFAULT_V2_API_URL, V0_API_URL, AsyncDaytona, DaytonaConfig
from daytona.v2 import DISABLED, ImageBuilder, ImageNotFoundError, Resources
from daytona.v2.daytona import _ambient

from ._v0 import SelfHostedClient
from .sandbox import DaytonaSandbox

if TYPE_CHECKING:
    from ag2.context import ConversationContext


@dataclass(slots=True)
class DaytonaResources:
    """Size of a Daytona sandbox. A field left as ``None`` uses Daytona's default.

    Attributes:
        cpu: vCPUs. Daytona v2 counts cores, and one core is two vCPUs.
        memory: Memory in GiB.
        disk: Disk in GiB. Daytona v2 provides at least 10.
    """

    cpu: int | None = None
    memory: int | None = None
    disk: int | None = None


class DaytonaEnvironment:
    """:class:`SandboxFactory` for :class:`DaytonaSandbox`.

    This is the backend object you hand to a tool::

        env = DaytonaEnvironment(api_key=Variable("daytona_key"), image="python:3.12")
        shell = SandboxShellTool(env)
        code = SandboxCodeTool(env)

    ``api_key``, ``api_url``, ``target``, ``snapshot``, ``image`` and ``env_vars`` accept a
    :class:`~ag2.annotations.Variable` for deferred resolution
    from ``context.variables`` — useful for per-tenant credentials or
    A/B-tested images. Variables are resolved on each :meth:`open` call.

    Sandboxes are **cached** by resolved parameters: opens with the same
    resolved values reuse one sandbox (state persists across tool
    calls); distinct values (e.g. per-tenant ``image=Variable(...)``) get
    distinct sandboxes. Cached sandboxes live until :meth:`aclose`, a
    per-sandbox atexit fallback, or their v2 ``lifetime``.
    """

    def __init__(
        self,
        *,
        api_key: "str | Variable | None" = None,  # pragma: allowlist secret
        api_url: "str | Variable | None" = None,
        target: "str | Variable | None" = None,
        snapshot: "str | Variable | None" = None,
        image: "str | ImageBuilder | Variable | None" = None,
        env_vars: "dict[str, str] | Variable | None" = None,
        resources: DaytonaResources | None = None,
        timeout: int = 60,
        create_timeout: int = 300,
        lifetime: int = 86400,
        workdir: str = "/workspace",
    ) -> None:
        """Configure the sandboxes this factory hands out.

        Args:
            api_key: API key for the selected server. Falls back to ``DAYTONA_API_KEY``.
            api_url: Base URL of a self-hosted Daytona v0 API. Falls back to
                ``DAYTONA_API_URL``. An unset URL or either standard Daytona
                Cloud URL selects v2, which respects ``DAYTONA_V2_API_URL``.
            target: Daytona region, such as ``"us"`` or ``"eu"``. Falls back
                to ``DAYTONA_TARGET``, then to your project's region.
            snapshot: Snapshot name on self-hosted v0, or the name or ID of
                an image pulled, built or captured on v2.
            image: Registry reference such as ``"python:3.12"`` on either
                backend, or a ``daytona.v2.ImageBuilder`` on v2.
            env_vars: Environment variables set in the sandbox.
            resources: Size of the sandbox. On v0 only applies to ``image``.
            timeout: Default per-command timeout in seconds.
            create_timeout: Seconds a new sandbox has to start, including its
                image and its wait for free capacity. A sandbox that does not
                start in time is deleted.
            lifetime: On v2, seconds after which Daytona deletes the sandbox, in use
                or not. The next call reports that it is gone, and the call
                after that starts a new one. It is the backstop if client
                cleanup never runs. Daytona allows at most a day, unless your
                organization or its plan sets another maximum.
            workdir: Sandbox-side directory for uploaded files. Commands run
                in the image's own working directory.

        Raises:
            ValueError: If both ``snapshot`` and ``image`` are given, a number
                of seconds is less than 1, or a non-string ``image`` is supplied
                on self-hosted v0 (checked when opening the sandbox).
        """
        if (
            snapshot is not None
            and image is not None
            and not isinstance(snapshot, Variable)
            and not isinstance(image, Variable)
        ):
            raise ValueError("Specify either `snapshot` or `image`, not both.")
        for name, seconds in (("timeout", timeout), ("create_timeout", create_timeout), ("lifetime", lifetime)):
            if seconds < 1:
                raise ValueError(f"`{name}` must be >= 1 second.")

        self._api_key = api_key
        self._api_url = api_url
        self._target = target
        self._snapshot = snapshot
        self._image = image
        self._env_vars = env_vars
        self._resources = resources
        self._timeout = timeout
        self._create_timeout = create_timeout
        self._lifetime = lifetime
        self._workdir = workdir

        self._cache: dict[Hashable, DaytonaSandbox] = {}
        self._cache_lock = threading.Lock()

    @asynccontextmanager
    async def open(
        self,
        context: "ConversationContext | None" = None,
    ) -> AsyncGenerator[DaytonaSandbox]:
        api_key = resolve_variable(self._api_key, context, param_name="api_key") if context else self._api_key
        api_url = resolve_variable(self._api_url, context, param_name="api_url") if context else self._api_url
        target = resolve_variable(self._target, context, param_name="target") if context else self._target
        snapshot = resolve_variable(self._snapshot, context, param_name="snapshot") if context else self._snapshot
        image = resolve_variable(self._image, context, param_name="image") if context else self._image
        env_vars = (
            resolve_variable(self._env_vars, context, param_name="env_vars") if context else self._env_vars
        ) or {}

        if (
            isinstance(api_key, Variable)
            or isinstance(api_url, Variable)
            or isinstance(target, Variable)
            or isinstance(snapshot, Variable)
            or isinstance(image, Variable)
        ):
            raise RuntimeError(
                "Daytona parameters given as Variable but no Context available to resolve them. "
                "Variables are only resolvable when SandboxCodeTool is invoked through an Agent."
            )
        if snapshot is not None and image is not None:
            raise ValueError("Specify either `snapshot` or `image`, not both.")
        self_hosted_url = _self_hosted_url(api_url)
        if self_hosted_url and image is not None and not isinstance(image, str):
            raise ValueError(
                "On self-hosted Daytona v0, pass a registry reference string as `image` or use `snapshot` instead. "
                "`ImageBuilder` requires Daytona v2."
            )
        # Keep the v0 region setting for callers moving to v2.
        target = target or _ambient("DAYTONA_TARGET")

        assert isinstance(env_vars, dict)

        key: Hashable = (
            api_key,
            self_hosted_url,
            None if self_hosted_url else (_ambient("DAYTONA_V2_API_URL") or DEFAULT_V2_API_URL).rstrip("/"),
            target,
            snapshot,
            repr(image),
            tuple(sorted(env_vars.items())),
            self._workdir,
            self._timeout,
        )

        with self._cache_lock:
            sandbox = self._cache.get(key)
            if sandbox is None or sandbox.closed:
                # Build the client only on a cache miss — a cache hit
                # reuses the existing sandbox and its client untouched.
                client: AsyncDaytona | SelfHostedClient
                if self_hosted_url:
                    client = SelfHostedClient(api_url=self_hosted_url, api_key=api_key, target=target)
                    params = {"env": env_vars, "snapshot": snapshot, "resources": self._resources}
                else:
                    client = AsyncDaytona(DaytonaConfig(api_key=api_key))
                    image = ImageBuilder.from_registry(image) if isinstance(image, str) else image or snapshot
                    params = {
                        "env": env_vars,
                        "resources": _sdk_resources(self._resources),
                        "region": target,
                        # Without a lifetime, Daytona deletes the sandbox after five minutes.
                        "lifecycle_policy": {
                            "timeout_seconds": self._lifetime,
                            "on_timeout": "delete",
                            "idle_expiry_seconds": DISABLED,
                        },
                    }
                sandbox = DaytonaSandbox(
                    client=client,
                    params=params,
                    image=image,
                    timeout=self._timeout,
                    create_timeout=self._create_timeout,
                    workdir=self._workdir,
                    api_key=api_key,
                )
                self._cache[key] = sandbox

        try:
            await sandbox.__aenter__()
        except ImageNotFoundError as e:
            if snapshot is None:
                raise
            raise ImageNotFoundError(
                f"Daytona v2 found no usable image {snapshot!r}. `snapshot` must name an image that was pulled, built or "
                "captured on v2. A snapshot copied from v0 can be listed there but not usable yet. Pass a registry "
                "reference or a `daytona.v2.ImageBuilder` as `image` instead."
            ) from e
        # Factory owns the lifecycle; do not delete on scope exit.
        yield sandbox

    async def aclose(self) -> None:
        """Delete every cached sandbox. Safe to call multiple times; a call
        retries the deletes that a previous one could not finish."""
        with self._cache_lock:
            cached = list(self._cache.items())
        for key, sandbox in cached:
            await sandbox.aclose()
            with self._cache_lock:
                if sandbox.sandbox_id is None and self._cache.get(key) is sandbox:
                    del self._cache[key]

    async def __aenter__(self) -> "DaytonaEnvironment":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def __deepcopy__(self, memo: dict) -> "DaytonaEnvironment":  # type: ignore[type-arg]
        # Shared resource handle: a copy is the SAME factory. The cached cloud
        # sandboxes (and the threading.Lock guarding them — not deepcopy-able)
        # are reused, not duplicated. This is what lets Agent.add_tool deepcopy
        # a SandboxShellTool / SandboxCodeTool backed by this environment.
        return self


def _self_hosted_url(api_url: str | None) -> str | None:
    url = api_url if api_url is not None else _ambient("DAYTONA_API_URL")
    url = (url or "").strip().rstrip("/")
    return None if url in ("", V0_API_URL, DEFAULT_V2_API_URL) else url


def _sdk_resources(resources: DaytonaResources | None) -> Resources | None:
    if resources is None:
        return None
    cpu = None if resources.cpu is None else resources.cpu / 2
    memory = None if resources.memory is None else resources.memory * 1024
    # Without a maximum, a sandbox can use, and is billed for, more CPU and memory
    # than requested. A maximum below Daytona's smallest disk is refused.
    return Resources(
        cpu=cpu,
        cpu_max=cpu,
        memory_mib=memory,
        memory_max_mib=memory,
        disk_mib=None if resources.disk is None else resources.disk * 1024,
    )
