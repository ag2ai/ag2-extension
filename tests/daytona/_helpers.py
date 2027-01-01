# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from ag2.testing import Gate
from aiohttp import web
from aiohttp.test_utils import TestServer

CREATED_AT = "2026-12-31T12:00:00Z"


@dataclass
class DaytonaApi:
    """Loopback control plane and toolbox for the real async SDK.

    The SDK checks every response against the v2 API contract, so a payload that
    drifts from it fails the tests.
    """

    url: str = ""
    credentials: list[str] = field(default_factory=list)
    images: list[dict[str, object]] = field(default_factory=list)
    creates: list[dict[str, object]] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    sandbox_fields: dict[str, object] = field(default_factory=dict)
    expired: set[str] = field(default_factory=set)
    commands: list[dict[str, object]] = field(default_factory=list)
    uploads: list[tuple[str, bytes]] = field(default_factory=list)
    removals: list[dict[str, str]] = field(default_factory=list)
    build_gate: Gate | None = None
    create_gate: Gate | None = None
    read_gate: Gate | None = None
    delete_gate: Gate | None = None
    exec_gate: Gate | None = None
    create_status: int = 202
    read_status: int = 200
    delete_status: int = 202
    exec_status: int = 201
    remove_status: int = 204
    image_status: str = "ready"
    sandbox_status: str = "running"
    """What a sandbox reports right after its create."""
    settled_status: str = "running"
    """What it reports afterwards, until it is deleted."""
    error: str | None = None
    code: str | None = None
    output: str = "ok"
    outcome: dict[str, object] = field(default_factory=lambda: {"reason": "exited", "exitCode": 0})

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/images", self.build)
        app.router.add_get("/images/{id}", self.image)
        app.router.add_post("/sandboxes", self.create)
        # No events ticket route: the SDK falls back to HTTP instead of opening a cloud WebSocket.
        app.router.add_get("/sandboxes/batch-wait", self.batch_wait)
        app.router.add_get("/sandboxes/{id}", self.read)
        app.router.add_delete("/sandboxes/{id}", self.delete)
        app.router.add_post("/toolbox/{id}/processes", self.execute)
        app.router.add_post("/toolbox/{id}/files/upload", self.upload)
        app.router.add_delete("/toolbox/{id}/files", self.remove)
        return app

    async def build(self, request: web.Request) -> web.Response:
        self.images.append(await request.json())
        if self.build_gate:
            await self.build_gate.pause()
        return web.json_response({"id": "img_1", "status": self.image_status}, status=202)

    async def image(self, request: web.Request) -> web.Response:
        return web.json_response({
            "id": request.match_info["id"],
            "name": None,
            "status": self.image_status,
            "error": "pip failed" if self.image_status == "failed" else None,
            "class": "linux",
            "origin": "registry",
            "source": {"type": "registry", "ref": "python:3.12"},
            "anonymous": True,
            "platform": False,
            "default": False,
            "deprecated": False,
            "bytes": 1,
            "layer_count": 1,
            "region_id": "us-east-iad-2",
            "region_ids": ["us-east-iad-2"],
            "retention": "idle",
            "format_version": 2,
            "format_outdated": False,
            "created_at": CREATED_AT,
            "updated_at": CREATED_AT,
        })

    async def create(self, request: web.Request) -> web.Response:
        self.credentials.append(request.headers["Authorization"])
        self.creates.append(await request.json())
        key = request.headers["Idempotency-Key"]
        self.keys.append(key)
        if self.create_status != 202:
            return self.refuse("creation denied", self.create_status)
        if self.create_gate:
            await self.create_gate.pause()
        sandbox_id = f"sbx_{list(dict.fromkeys(self.keys)).index(key) + 1}"
        return web.json_response(
            {
                "id": sandbox_id,
                "status": self.sandbox_status,
                "error": self.error if self.sandbox_status == "failed" else None,
                "access_token": "sandbox-token",
                "access_token_expires_at": None,
                "toolbox_proxy_url": f"{self.url}/toolbox",
                "wait_cap_seconds": 0,
            },
            status=202,
        )

    def status(self, sandbox_id: str) -> str:
        return "deleted" if sandbox_id in self.expired else self.settled_status

    async def read(self, request: web.Request) -> web.Response:
        if self.read_status != 200:
            return self.refuse("cannot read", self.read_status)
        return web.json_response(self.details(request.match_info["id"]))

    async def batch_wait(self, request: web.Request) -> web.Response:
        return web.json_response({"sandboxes": [self.details(i) for i in request.query["ids"].split(",")]})

    def details(self, sandbox_id: str) -> dict[str, object]:
        return {
            "id": sandbox_id,
            "name": sandbox_id,
            "class": "linux",
            "status": self.status(sandbox_id),
            "error": self.error,
            "region_id": "us-east-iad-2",
            "persistent": False,
            "spot": False,
            "kvm": False,
            "cpu": 0.5,
            "cores_max": 16,
            "gpu_count": 0,
            "memory_mib": 1024,
            "memory_max_mib": 32768,
            "disk_mib": 10240,
            "disk_max_mib": 262144,
            "labels": {},
            "port_map": [],
            "start_pending": False,
            "last_error": None,
            "created_at": CREATED_AT,
            "updated_at": CREATED_AT,
            "toolbox_proxy_url": f"{self.url}/toolbox",
            "version": 3,
        }

    async def delete(self, request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != self.credentials[-1]:
            return self.refuse("unauthorized", 401)
        sandbox_id = request.match_info["id"]
        self.deletes.append(sandbox_id)
        if self.delete_gate:
            await self.delete_gate.pause()
        if self.delete_status != 202:
            return self.refuse("cannot delete", self.delete_status)
        self.expired.add(sandbox_id)
        return web.json_response({"id": sandbox_id, "status": "deleting"}, status=202)

    async def execute(self, request: web.Request) -> web.Response:
        self.commands.append(await request.json())
        if self.exec_gate:
            await self.exec_gate.pause()
        if self.status(request.match_info["id"]) == "deleted":
            return self.refuse("unknown sandbox", 404)
        if self.exec_status != 201:
            return self.refuse("command failed", self.exec_status)
        frames = [{"cursor": "c1", "channel": "stdout", "timestamp": 1, "data": self.output}] if self.output else []
        return web.json_response(
            {
                "id": "p_1",
                "kind": "exec",
                "system": False,
                "login": False,
                "cwd": "/root",
                "stdin": "closed",
                "keepLogs": "on_exit_ttl",
                "state": "terminal",
                "createdAt": CREATED_AT,
                "truncatedHead": False,
                "logs": {"frames": frames, "nextCursor": "c1", "truncatedHead": False, "eof": True},
                **self.outcome,
            },
            status=201,
        )

    async def upload(self, request: web.Request) -> web.Response:
        if self.status(request.match_info["id"]) == "deleted":
            return self.refuse("unknown sandbox", 404)
        form = await request.post()
        [file] = form.values()
        assert isinstance(file, web.FileField)
        self.uploads.append((request.query["path"], file.file.read()))
        return web.Response()

    async def remove(self, request: web.Request) -> web.Response:
        if self.status(request.match_info["id"]) == "deleted":
            return self.refuse("unknown sandbox", 404)
        self.removals.append(dict(request.query))
        if self.remove_status != 204:
            return self.refuse("cannot remove", self.remove_status)
        return web.Response(status=204)

    def refuse(self, message: str, status: int) -> web.Response:
        code = {"code": self.code} if self.code else {}
        return web.json_response({"message": message, "source": "DAYTONA_API", **code}, status=status)


class _SelfHostedApi(DaytonaApi):
    """The v0 control plane and toolbox use different routes and wire formats from v2."""

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/api/sandbox", self.create)
        app.router.add_get("/api/sandbox/{id}", self.read)
        app.router.add_delete("/api/sandbox/{id}", self.delete)
        app.router.add_post("/api/toolbox/{id}/process/execute", self.execute)
        app.router.add_post("/api/toolbox/{id}/files/bulk-upload", self.upload)
        app.router.add_delete("/api/toolbox/{id}/files", self.remove)
        return app

    def sandbox(self, sandbox_id: str, state: str) -> web.Response:
        # The public v0.189.0 server omits kvm, even on single-sandbox responses.
        return web.json_response({
            "id": sandbox_id,
            "name": sandbox_id,
            "organizationId": "test-org",
            "user": "test-user",
            "env": {},
            "labels": {},
            "public": False,
            "networkBlockAll": True,
            "target": "local",
            "cpu": 1,
            "gpu": 0,
            "memory": 2,
            "disk": 8,
            "state": state,
            "errorReason": self.error,
            "toolboxProxyUrl": f"{self.url}/toolbox",
            **self.sandbox_fields,
        })

    async def create(self, request: web.Request) -> web.Response:
        self.credentials.append(request.headers["Authorization"])
        self.creates.append(await request.json())
        if self.create_status == 307:
            raise web.HTTPTemporaryRedirect(location="/api/toolbox/sb-1/process/execute")
        if self.create_status != 200:
            return web.json_response({"message": "creation denied"}, status=self.create_status)
        return self.sandbox(f"sb-{len(self.creates)}", self.sandbox_status)

    async def read(self, request: web.Request) -> web.Response:
        sandbox_id = request.match_info["id"]
        self.reads.append(sandbox_id)
        if self.read_gate:
            await self.read_gate.pause()
        if sandbox_id in self.expired:
            return self.refuse("unknown sandbox", 404)
        return self.sandbox(sandbox_id, self.settled_status)

    async def delete(self, request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != self.credentials[-1]:
            return self.refuse("unauthorized", 401)
        sandbox_id = request.match_info["id"]
        self.deletes.append(sandbox_id)
        if sandbox_id in self.expired:
            return self.refuse("unknown sandbox", 404)
        if self.delete_status not in (200, 204):
            return self.refuse("cannot delete", self.delete_status)
        self.expired.add(sandbox_id)
        if self.delete_status == 204:
            return web.Response(status=204)
        return self.sandbox(sandbox_id, "destroyed")

    async def execute(self, request: web.Request) -> web.Response:
        self.commands.append(await request.json())
        return web.json_response({"result": "self-hosted", "exitCode": 0})

    async def upload(self, request: web.Request) -> web.Response:
        form = await request.post()
        path, file = form["files[0].path"], form["files[0].file"]
        assert isinstance(path, str) and isinstance(file, web.FileField)
        self.uploads.append((path, file.file.read()))
        return web.Response()


@asynccontextmanager
async def self_hosted() -> AsyncGenerator[DaytonaApi]:
    server = _SelfHostedApi(
        create_status=200, delete_status=200, remove_status=200, sandbox_status="creating", settled_status="started"
    )
    async with TestServer(server.app(), host="127.0.0.1") as http:
        server.url = str(http.make_url("/api"))
        yield server
