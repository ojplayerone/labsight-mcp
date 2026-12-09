"""HTTP transport: bearer token, Host check, Origin check, health check and failure limit."""

from __future__ import annotations

import contextlib

import httpx
import pytest

from labsight_mcp import http as http_mod
from labsight_mcp.http import build_app
from labsight_mcp.server import build_server
from tests.test_server import labsight

MCP_TOKEN = "m" * 40
GOOD = {
    "Authorization": f"Bearer {MCP_TOKEN}",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "MCP-Protocol-Version": "2025-06-18",
}
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
}


@pytest.fixture(autouse=True)
def fast_failures(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(http_mod.asyncio, "sleep", no_sleep)


@contextlib.asynccontextmanager
async def mcp_http():
    server = build_server(labsight())
    app = build_app(server, MCP_TOKEN, ["mcp.test"])
    async with server.session_manager.run():  # what the app's lifespan does in production
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mcp.test") as c:
            yield c


async def test_healthz_needs_no_token():
    async with mcp_http() as client:
        r = await client.get("/healthz")
        assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_missing_and_wrong_token():
    async with mcp_http() as client:
        r = await client.post("/mcp", json=INIT)
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Bearer")
        r = await client.post("/mcp", json=INIT, headers={**GOOD, "Authorization": "Bearer nope"})
        assert r.status_code == 401


async def test_unknown_path_still_needs_token():
    async with mcp_http() as client:
        assert (await client.get("/anything")).status_code == 401


async def test_failure_limit():
    async with mcp_http() as client:
        for _ in range(http_mod.FAIL_LIMIT):
            await client.post("/mcp", json=INIT)
        r = await client.post("/mcp", json=INIT, headers=GOOD)
        assert r.status_code == 429


def test_weak_token_refused():
    with pytest.raises(ValueError):
        build_app(build_server(labsight()), "short", ["x"])


async def test_good_token_initialize_and_call_tool():
    async with mcp_http() as client:
        r = await client.post("/mcp", json=INIT, headers=GOOD)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["serverInfo"]["name"] == "labsight"
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "lab_overview", "arguments": {}}}
        r = await client.post("/mcp", json=call, headers=GOOD)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["structuredContent"]["verdict"] in ("healthy", "warning", "critical")


async def test_wrong_host_refused():
    async with mcp_http() as client:
        r = await client.post("/mcp", json=INIT, headers={**GOOD, "Host": "evil.example"})
        assert r.status_code in (400, 421)


async def test_browser_origin_refused():
    async with mcp_http() as client:
        r = await client.post("/mcp", json=INIT, headers={**GOOD, "Origin": "https://evil.example"})
        assert r.status_code in (400, 403)
