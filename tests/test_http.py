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


STATS_TOKEN = "s" * 40


@contextlib.asynccontextmanager
async def mcp_http_stats(stats_token: str = STATS_TOKEN):
    from labsight_mcp.audit import Audit

    audit = Audit()
    server = build_server(labsight(), audit)
    app = build_app(server, MCP_TOKEN, ["mcp.test"], audit, stats_token)
    async with server.session_manager.run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mcp.test") as c:
            yield c


async def test_stats_off_without_token():
    async with mcp_http_stats(stats_token="") as client:
        assert (await client.get("/stats", headers={"Authorization": f"Bearer {MCP_TOKEN}"})).status_code == 404


async def test_stats_needs_its_own_token_and_records_calls():
    async with mcp_http_stats() as client:
        # The MCP token does not open /stats, and the stats token does not open /mcp.
        assert (await client.get("/stats", headers={"Authorization": f"Bearer {MCP_TOKEN}"})).status_code == 401
        r = await client.post("/mcp", json=INIT, headers={**GOOD, "Authorization": f"Bearer {STATS_TOKEN}"})
        assert r.status_code == 401
        await client.post("/mcp", json=INIT, headers=GOOD)
        call = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "backup_status", "arguments": {"older_than_hours": 1}},
        }
        await client.post("/mcp", json=call, headers=GOOD)
        r = await client.get("/stats", headers={"Authorization": f"Bearer {STATS_TOKEN}"})
        assert r.status_code == 200
        s = r.json()
        assert s["version"] and s["calls_total"] == 1 and s["per_tool"] == {"backup_status": 1}
        assert s["recent"][0]["tool"] == "backup_status" and s["recent"][0]["ok"] is True
        assert "older_than_hours" not in r.text  # arguments are never recorded
        assert s["auth_failures"]["total"] == 2 and s["auth_failures"]["last_hour"] == 2
        assert (await client.post("/stats", headers={"Authorization": f"Bearer {STATS_TOKEN}"})).status_code == 405


def test_stats_token_must_differ():
    with pytest.raises(ValueError):
        build_app(build_server(labsight()), MCP_TOKEN, ["x"], None, MCP_TOKEN)
    with pytest.raises(ValueError):
        build_app(build_server(labsight()), MCP_TOKEN, ["x"], None, "short")
