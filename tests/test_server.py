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
    "ha_status",
    "replication_status",
    "recent_tasks",
    "task_log",
    "network_events",
    "topology",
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
    for name in EXPECTED_TOOLS - {"task_log", "network_events", "topology"}:  # need Labsight's detail endpoints (below)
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
    assert len(tools) == len(EXPECTED_TOOLS)
    assert "upid" in tools["task_log"].input_schema["required"]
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


# ---------------------------------------------------------------- 0.6.0 diagnostic tools
async def test_ha_status():
    out = await call(build_server(labsight()), "ha_status")
    ha = out["ha"]
    assert ha["quorum"] == "OK" and ha["lrm"] and ha["services"]


async def test_replication_status_filters():
    s = build_server(labsight())
    allj = await call(s, "replication_status")
    assert allj["count"] == len(SUMMARY["compute"]["replication"])
    bad = await call(s, "replication_status", only_problems=True)
    assert bad["count"] == 0


async def test_recent_tasks_and_filters():
    s = build_server(labsight())
    out = await call(s, "recent_tasks")
    assert out["count"] and out["tasks"][0]["upid"].startswith("UPID:")
    vz = await call(s, "recent_tasks", task_type="vzdump")
    assert vz["tasks"] and all(t["type"] == "vzdump" for t in vz["tasks"])


async def test_compute_status_stays_compact():
    out = await call(build_server(labsight()), "compute_status")
    assert "recent_tasks" not in out["compute"] and "ha" not in out["compute"]


async def test_task_log_calls_detail_endpoint():
    seen: list = []
    log = {"node": "pve1", "type": "vzdump", "status": "stopped", "exitstatus": "OK", "lines": ["TASK OK"]}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=log)

    client = LabsightClient("http://dashboard:8000", TOKEN, transport=httpx.MockTransport(handler))
    upid = SUMMARY["compute"]["recent_tasks"][0]["upid"]
    out = await call(build_server(client), "task_log", upid=upid, lines=50)
    assert out["lines"] == ["TASK OK"]
    req = seen[0]
    assert req.url.path == "/api/v1/task-log" and req.url.params["upid"] == upid
    assert req.headers["authorization"] == f"Bearer {TOKEN}"


async def test_task_log_rejects_non_upid():
    async with Client(build_server(labsight())) as c:
        res = await c.call_tool("task_log", {"upid": "../../etc/passwd"})
        assert res.is_error


async def test_task_log_old_labsight_says_so():
    async with Client(build_server(labsight(status=404, body={"detail": "not found"}))) as c:
        res = await c.call_tool("task_log", {"upid": "UPID:pve1:00000001:00A1B2C3:00000001:vzdump:100:root@pam:"})
        assert res.is_error and "1.18.0" in res.content[0].text


async def test_network_events_passes_filters():
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "hours": 6,
                "match": "doorbell",
                "total": 1,
                "events": [
                    {"time": 1, "key": "CLIENT_DISCONNECTED_WIRELESS_2", "text": "Doorbell disconnected from Cameras."}
                ],
            },
        )

    client = LabsightClient("http://dashboard:8000", TOKEN, transport=httpx.MockTransport(handler))
    out = await call(build_server(client), "network_events", hours=6, match="doorbell", limit=1000)
    assert out["events"][0]["key"] == "CLIENT_DISCONNECTED_WIRELESS_2"
    q = seen[0].url.params
    assert seen[0].url.path == "/api/v1/network-events" and q["match"] == "doorbell" and q["limit"] == "500"


async def test_network_events_off_is_explained():
    async with Client(build_server(labsight(status=404, body={"detail": "off"}))) as c:
        res = await c.call_tool("network_events", {})
        assert res.is_error and "network_events" in res.content[0].text


# ---------------------------------------------------------------- 0.7.0 topology
MAPS = json.loads((Path(__file__).parent / "topology.json").read_text())  # recorded from Labsight's demo mode


def maps(seen: list) -> LabsightClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=MAPS[request.url.params["layer"]])

    return LabsightClient("http://dashboard:8000", TOKEN, transport=httpx.MockTransport(handler))


async def test_topology_layers():
    seen: list = []
    server = build_server(maps(seen))
    net = await call(server, "topology")
    assert seen[0].url.path == "/api/v1/topology" and net["layer"] == "network"
    assert any(e["status"] == "blocked" for e in net["links"]) and "as_of_seconds_ago" in net
    power = await call(server, "topology", layer="power")
    ups = {n["name"] for n in power["nodes"] if n["type"] == "ups"}
    assert ups and any(n.get("under") in ups for n in power["nodes"])


async def test_topology_errors():
    seen: list = []
    async with Client(build_server(maps(seen))) as c:
        assert (await c.call_tool("topology", {"layer": "secrets"})).is_error and not seen
    async with Client(build_server(labsight(status=404, body={"detail": "Not Found"}))) as c:
        res = await c.call_tool("topology", {})
        assert res.is_error and "1.23.0" in res.content[0].text
