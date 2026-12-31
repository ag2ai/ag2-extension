# Copyright (c) 2026, AG2ai, Inc., AG2ai open-source projects maintainers and core contributors
#
# SPDX-License-Identifier: Apache-2.0

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from tests._gate import Gate

CREATED_AT = "2026-12-31T12:00:00Z"


@dataclass
class DaytonaApi:
    """Loopback control plane, state stream and toolbox for the real async SDK.

    The SDK checks every response against the v2 API contract, so a payload that
    drifts from it fails the tests.
    """

    url: str = ""
    credentials: list[str] = field(default_factory=list)
    images: list[dict[str, object]] = field(default_factory=list)
    creates: list[dict[str, object]] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    connections: list[asyncio.Task[None]] = field(default_factory=list)
    commands: list[dict[str, object]] = field(default_factory=list)
    uploads: list[tuple[str, bytes]] = field(default_factory=list)
    removals: list[dict[str, str]] = field(default_factory=list)
    create_gate: Gate | None = None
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
        app.router.add_get("/sandboxes/{id}", self.read)
        app.router.add_delete("/sandboxes/{id}", self.delete)
        app.router.add_post("/events/{region}/ticket", self.ticket)
        app.router.add_get("/events/{region}", self.events)
        app.router.add_post("/toolbox/{id}/processes", self.execute)
        app.router.add_post("/toolbox/{id}/files/upload", self.upload)
        app.router.add_delete("/toolbox/{id}/files", self.remove)
        return app

    async def build(self, request: web.Request) -> web.Response:
        self.images.append(await request.json())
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
        return "deleted" if sandbox_id in self.deletes and self.delete_status == 202 else self.settled_status

    async def read(self, request: web.Request) -> web.Response:
        if self.read_status != 200:
            return self.refuse("cannot read", self.read_status)
        sandbox_id = request.match_info["id"]
        return web.json_response({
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
        })

    async def delete(self, request: web.Request) -> web.Response:
        if request.headers.get("Authorization") != self.credentials[-1]:
            return self.refuse("unauthorized", 401)
        sandbox_id = request.match_info["id"]
        self.deletes.append(sandbox_id)
        assert request.task is not None
        self.connections.append(request.task)
        if self.delete_gate:
            await self.delete_gate.pause()
        if self.delete_status != 202:
            return self.refuse("cannot delete", self.delete_status)
        return web.json_response({"id": sandbox_id, "status": "deleting"}, status=202)

    async def ticket(self, request: web.Request) -> web.Response:
        return web.json_response({"ticket": "one-time", "expires_in_ms": 30000, "subprotocol": "daytona.events.v1"})

    async def events(self, request: web.Request) -> web.WebSocketResponse:
        stream = web.WebSocketResponse(protocols=("daytona.events.v1",))
        await stream.prepare(request)
        async for message in stream:
            frame = message.json()
            for item in frame["ids"] if frame["type"] == "subscribe" else ():
                await stream.send_json({
                    "type": "snapshot",
                    "id": item["id"],
                    "status": self.status(item["id"]),
                    "version": 3,
                    "error": self.error,
                })
        return stream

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
        self.removals.append(dict(request.query))
        if self.remove_status != 204:
            return self.refuse("cannot remove", self.remove_status)
        return web.Response(status=204)

    def refuse(self, message: str, status: int) -> web.Response:
        code = {"code": self.code} if self.code else {}
        return web.json_response({"message": message, "source": "DAYTONA_API", **code}, status=status)


@pytest_asyncio.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[DaytonaApi]:
    daytona = DaytonaApi()
    async with TestServer(daytona.app(), host="127.0.0.1") as server:
        daytona.url = str(server.make_url("")).rstrip("/")
        monkeypatch.setenv("DAYTONA_V2_API_URL", daytona.url)
        try:
            yield daytona
        finally:
            for gate in (daytona.create_gate, daytona.delete_gate, daytona.exec_gate):
                if gate:
                    gate.release()
