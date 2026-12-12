"""Tools against a recorded Labsight demo summary, plus the Labsight client's error handling."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from mcp import Client

from labsight_mcp.client import LabsightClient, LabsightError
from labsight_mcp.server import MAX_STR, build_server

SUMMARY = json.loads((Path(__file__).parent / "summary.json").read_text())
TOKEN = "k" * 40
EXPECTED_TOOLS = {
    "lab_overview",
    "list_alerts",
    "compute_status",
    "backup_status",
    "container_status",
    "network_status",
    "website_status",
    "pending_updates",
    "service_status",
    "github_status",
    "disk_health",
}


def labsight(status: int = 200, body: object = SUMMARY, seen: list | None = None) -> LabsightClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    return LabsightClient("http://dashboard:8000", TOKEN, transport=httpx.MockTransport(handler))


async def call(server, tool: str, **args) -> dict:
    async with Client(server) as c:
        res = await c.call_tool(tool, args)
        assert not res.is_error, res
        return res.structured_content


async def test_tools_are_all_read_only():
    async with Client(build_server(labsight())) as c:
        tools = (await c.list_tools()).tools
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for t in tools:
        assert t.annotations.read_only_hint is True, t.name
        assert t.annotations.destructive_hint is False, t.name


async def test_overview():
    out = await call(build_server(labsight()), "lab_overview")
    assert out["verdict"] in ("healthy", "warning", "critical")
    assert out["cluster"]["nodes"] == len(SUMMARY["compute"]["nodes"])
    assert out["containers"]["total"] == sum(h["total"] for h in SUMMARY["containers"])
    assert "as_of_seconds_ago" in out


async def test_alert_filter():
    out = await call(build_server(labsight()), "list_alerts", level="warning")
    assert all(a["level"] == "warning" for a in out["alerts"])
    assert out["count"] == sum(1 for a in SUMMARY["alerts"] if a["level"] == "warning")


async def test_backup_filter():
    srv = build_server(labsight())
    everything = await call(srv, "backup_status")
    old = await call(srv, "backup_status", older_than_hours=1000000)
    assert everything["guests"] and old["guests"] == []


async def test_container_problems_only():
    out = await call(build_server(labsight()), "container_status", only_problems=True)
    for host in out["hosts"]:
        assert all(c["state"] != "running" or "unhealthy" in str(c["status"]) for c in host["containers"])


async def test_every_tool_runs():
    srv = build_server(labsight())
    for name in EXPECTED_TOOLS:
        await call(srv, name)


async def test_missing_section_is_explained():
    out = await call(build_server(labsight(body={"site": "x", "alerts": [], "updates": []})), "compute_status")
    assert "not connected" in out["compute"]


async def test_long_values_are_capped():
    body = {**SUMMARY, "alerts": [{"level": "info", "source": "x", "text": "A" * 5000}]}
    out = await call(build_server(labsight(body=body)), "list_alerts")
    assert len(out["alerts"][0]["text"]) <= MAX_STR + 1


async def test_token_is_sent_and_response_cached():
    seen: list[httpx.Request] = []
    client = labsight(seen=seen)
    await client.summary()
    await client.summary()
    assert len(seen) == 1
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert seen[0].url.path == "/api/v1/summary"


@pytest.mark.parametrize(("status", "hint"), [(401, "token"), (403, "api.from"), (404, "1.6.0"), (500, "HTTP 500")])
async def test_labsight_errors_are_short_and_safe(status, hint):
    with pytest.raises(LabsightError) as err:
        await labsight(status=status, body={"secret": TOKEN}).summary()
    assert hint in str(err.value)
    assert TOKEN not in str(err.value)


async def test_tool_error_does_not_leak_token():
    async with Client(build_server(labsight(status=401))) as c:
        res = await c.call_tool("lab_overview", {})
    assert res.is_error
    text = json.dumps(res.model_dump(mode="json"))
    assert "refused the API token" in text  # a useful hint reaches the assistant
    assert TOKEN not in text


def test_client_refuses_weak_config():
    with pytest.raises(ValueError):
        LabsightClient("", TOKEN)
    with pytest.raises(ValueError):
        LabsightClient("http://x", "short")


async def test_failed_tool_calls_are_audited():
    from labsight_mcp.audit import Audit

    audit = Audit()
    server = build_server(labsight(status=500), audit)
    async with Client(server) as c:
        res = await c.call_tool("lab_overview", {})
    assert res.is_error
    s = audit.stats("t")
    assert s["calls_total"] == 1 and s["errors_total"] == 1 and s["recent"][0]["ok"] is False


async def test_tool_schemas_survive_tracking():
    server = build_server(labsight())
    tools = {t.name: t for t in await server.list_tools()}
    assert len(tools) == 11
    assert "only_problems" in tools["disk_health"].input_schema["properties"]
    assert "older_than_hours" in tools["backup_status"].input_schema["properties"]
    assert tools["list_alerts"].input_schema["properties"]["level"]["enum"] == ["all", "critical", "warning", "info"]


async def test_disk_health():
    srv = build_server(labsight())
    everything = await call(srv, "disk_health")
    assert everything["total"] == 12 and len(everything["proxmox_disks"]) == 6
    assert len(everything["unas"]["disks"]) == 6 and everything["unas"]["pools"][0]["raid"][0]["can_lose"] == 1
    assert everything["need_attention"] == 1  # the demo's 83% worn disk
    worn = await call(srv, "disk_health", only_problems=True)
    assert [d["used_pct"] for d in worn["proxmox_disks"]] == [83] and worn["unas"]["disks"] == []
    assert "serial" not in json.dumps(everything) and "/dev/" not in json.dumps(everything)
    old = build_server(labsight(body={k: v for k, v in SUMMARY.items() if k not in ("disks", "unas")}))
    assert "not available" in (await call(old, "disk_health"))["disks"]
    nas_only = build_server(labsight(body={k: v for k, v in SUMMARY.items() if k != "disks"}))
    assert "proxmox_disks" not in await call(nas_only, "disk_health")


async def test_backups_include_snapshots_and_guest_rates():
    srv = build_server(labsight())
    b = await call(srv, "backup_status")
    assert len(b["snapshots"]) == 2 and all(isinstance(x["age_days"], float) for x in b["snapshots"])
    c = await call(srv, "compute_status")
    g = c["compute"]["guests"][0]
    assert {"cpu_pct", "mem_pct", "netin_bps", "diskwrite_bps"} <= set(g)
    old = build_server(labsight(body={k: v for k, v in SUMMARY.items() if k != "snapshots"}))
    assert "snapshots" not in await call(old, "backup_status")
