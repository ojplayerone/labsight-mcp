# labsight-mcp

[![CI](https://github.com/ojplayerone/labsight-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/ojplayerone/labsight-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![MCP](https://img.shields.io/badge/MCP-read--only-6E56CF)

**Ask your homelab how it's doing, from Claude.** A small, **read-only** [Model Context Protocol](https://modelcontextprotocol.io) server that gives an AI assistant a safe view of your lab through [Labsight](https://github.com/ojplayerone/labsight).

> *"Is anything broken in the lab?"* · *"Which guests haven't been backed up in the last day?"* · *"What updates are waiting, and how do I apply them?"* · *"Is my website's certificate OK?"*

It can't change anything. There are no write tools, and the data it reads is a curated summary with no addresses, secrets or physical-security information.

```
 Claude (desktop, web, iPhone)          your LAN
 ─────────────────────────────          ─────────────────────────────────────────────────────────
                                         ┌──────────────┐  /mcp only  ┌──────────────┐  read-only   ┌──────────┐
   MCP client ── HTTPS + bearer ───────▶ │ Caddy :8444  │ ──────────▶ │ labsight-mcp │ ── API ────▶ │ Labsight │ ──▶ Proxmox, PBS,
   (LAN/VPN, or a locked-down tunnel)    │ LAN only     │             │ no port      │  own token   │ LAN only │     UniFi, Portainer…
                                         └──────────────┘             └──────────────┘              └──────────┘
```

## Tools

All tools are annotated `readOnlyHint: true`, `destructiveHint: false`.

| Tool | What it answers |
|---|---|
| `lab_overview` | Verdict (healthy / warning / critical), alert counts, cluster, guests, backups, containers, websites, pending updates, unreachable sources. Start here. |
| `list_alerts` | Current alerts, optionally one level (`critical`, `warning`, `info`). |
| `compute_status` | Proxmox quorum, nodes (CPU, memory, uptime), VMs/CTs with node and HA state, storage use, failing replication. |
| `backup_status` | PBS datastore use and hours since each guest's last backup (`older_than_hours` filter). |
| `disk_health` | Disk health: S.M.A.R.T. of the Proxmox nodes' physical disks, plus the UniFi Drive NAS pool (RAID redundancy, cache, scrub) and every bay (`only_problems` filter). Needs Labsight 1.9.0+ (NAS: 1.11.0+). |
| `container_status` | Docker containers per host from Portainer (`only_problems` filter). |
| `network_status` | UniFi devices: state, model, firmware, waiting updates, client counts. |
| `website_status` | Up/down, HTTP code, response time, TLS days left, missing security headers, CI. |
| `pending_updates` | Everything waiting to be updated, each with a hint on how. |
| `service_status` | Self-hosted service checks plus Home Assistant health. |
| `github_status` | CI, open PRs, Dependabot alerts and latest release per repo. |
| `ha_status` | Proxmox HA manager: quorum, master, fencing, each node's LRM, every HA resource and the HA rules. Labsight 1.18.0+. |
| `replication_status` | Every replication job: minutes since the last sync, duration, next run, schedule, rate, fail count and last error (`only_problems` filter). Labsight 1.18.0+. |
| `recent_tasks` | Proxmox tasks of the last 24 h with their `upid` (`only_failed`, `task_type`, `guest_id` filters). Labsight 1.18.0+. |
| `task_log` | Status and last 10–300 lines of one task, by `upid`, addresses removed. Labsight 1.18.0+. |
| `network_events` | UniFi Network event log by name (Wi-Fi connects, drops and roams with SSID/AP/signal, wired port up/down, admin access), last 0.25–72 h, text filter. No addresses. Labsight 1.18.0+ with `api.network_events: true` (off by default). |
| `topology` | How the lab fits together, one layer per call: `network` (ports, speeds, PoE, slow or blocked links), `compute`, `storage`, `power`. Names only; clients are a count per device. Labsight 1.23.0+ |
| `history_metrics` | Which metrics have history and their keys (Proxmox node/guest metrics from Proxmox's own records, everything else recorded by Labsight), with a text filter and since when Labsight has been recording. Labsight 2.0.0+. |
| `history` | 1–12 metrics over 1 h to 2 y (`end_hours_ago` moves the window back): first, last, average, min and max with times, change, trend per day, "days until 100 % at this pace" for a rising percentage, and up to 200 points. Labsight 2.0.0+. |
| `events` | The event timeline, newest first: alerts raised and cleared, backups, migrations, power, updates; UniFi network and Protect security events only if Labsight's `api.network_events` / `api.include_security` allow them (`kinds`, text filter). Labsight 2.0.0+. |

## Security model

Designed for one rule: **an AI assistant should be able to look, never touch, and never learn more than it needs.**

| Threat | Mitigation |
|---|---|
| The assistant (or a prompt injection) tries to change something | There is nothing to call: no write tools. Labsight's API is read-only too, and Labsight's own connectors use read-only tokens. |
| Prompt injection hidden in lab data (e.g. a container named "ignore previous instructions…") | Tool results are structured JSON, every string is capped at 300 characters and lists at 200 items, and the server instructions tell the model to treat values as data. With no write tools, the worst case is a misleading answer. |
| Too much data leaves the house | Labsight's `/api/v1/summary` is curated: **no IP or MAC addresses, client lists, internal URLs, notes, tokens or camera snapshots**. UniFi Protect (alarm state, sirens, door/motion sensors, cameras) is **excluded by default**, because it would tell an outsider when the home is empty. Task logs and network events are free text from other systems: Labsight replaces IP addresses, MAC addresses and URLs in them, and renders UniFi events from names only. Network events are **off by default** (`api.network_events`), because Wi-Fi drops include cameras and doorbells. |
| Stolen MCP token | Read-only summary only. If you expose it remotely, the Cloudflare rule below also requires the request to come from Anthropic's published IP ranges. Rotate by changing `MCP_TOKEN` and restarting. |
| Brute force | Constant-time token compare, 0.5 s delay per failure, and after 20 failures in a minute every request gets 429 for a minute. Add Cloudflare rate limiting if remote. |
| A compromised MCP container reaching further | It holds only a Labsight API token that reads the summary. It has no session cookie, no password, and no route to Labsight's UI actions. Labsight's own Caddy answers 404 for `/api/v1/*`, so the API is not reachable from the LAN either. |
| DNS rebinding / a malicious web page calling the server from your browser | `Host` must match `MCP_ALLOWED_HOSTS` (421 otherwise) and any browser `Origin` is refused (403). |
| Container hardening | Non-root (uid 10001), read-only filesystem, all capabilities dropped, `no-new-privileges`, no published port (only the sidecar Caddy can reach it), 64 KB request limit. |
| Supply chain | Pinned MCP SDK, Dependabot, CodeQL, gitleaks on the full history in CI, image build provenance attestation. |
| Knowing what the assistant looked at | Every tool call is recorded in memory: time, tool name, ok/error, duration. **Never the arguments or the results.** Failed token attempts are counted. Labsight 1.8+ shows it on its MCP page via `GET /stats`, which needs its own token (`MCP_STATS_TOKEN`), is off without it, and is never proxied by Caddy. |
| Errors leaking details | Errors are short, fixed messages ("Labsight refused the API token…"). Unexpected exceptions reach the assistant only as "Error executing tool". |

**What it doesn't protect against:** whatever the tools return becomes part of your conversation with the assistant, and is handled under that provider's data settings. Keep `api.include_security` off unless you've thought about that.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Setup

Runs on the same Docker host as Labsight. You need **Labsight 1.6.0 or later**.

### 1. Turn on Labsight's read-only API

In Labsight's folder:

```bash
docker compose run --rm dashboard python -m app.cli api-token   # prints a token for both sides
```

- Labsight `.env`: `DASH_API_TOKEN=<token>`
- Labsight `config/config.yaml`:

  ```yaml
  api:
    from: [172.16.0.0/12]        # Docker networks; narrow to Labsight's network subnet if you like
    include_security: false
  ```

- `docker compose up -d`

### 2. Start labsight-mcp

```bash
git clone https://github.com/ojplayerone/labsight-mcp.git && cd labsight-mcp
cp .env.example .env && chmod 600 .env
docker network ls | grep dash          # Labsight's network name, e.g. labsight_dash
docker compose run --rm mcp labsight-mcp --new-token    # MCP_TOKEN for your AI clients
nano .env                              # MCP_HOST, LABSIGHT_NETWORK, LABSIGHT_API_TOKEN, MCP_TOKEN
docker compose up -d
curl -sk https://<MCP_HOST>:8444/mcp -o /dev/null -w '%{http_code}\n'   # 401 = up and protected
```

Caddy uses its own local CA. To let LAN clients verify it, copy its root certificate:

```bash
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./labsight-mcp-root.crt
```

### 3. Connect a client

**Claude Code (on your LAN or VPN):**

```bash
export NODE_EXTRA_CA_CERTS=/path/to/labsight-mcp-root.crt
claude mcp add --transport http labsight https://<MCP_HOST>:8444/mcp --header "Authorization: Bearer <MCP_TOKEN>"
```

**MCP Inspector** (for testing): `npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*, URL as above, header `Authorization: Bearer <MCP_TOKEN>`.

**Claude on the web, desktop and iPhone (custom connector).** Custom connectors are called from Anthropic's cloud, not from your device, so the server must be reachable from the internet on port 443. Only do this with all three layers:

1. **Cloudflare Tunnel** (no port forward): public hostname `mcp.example.com`, path `^/mcp$`, service `https://<MCP_HOST>:8444`. In *Origin request settings*, set *HTTP Host Header* and *Origin Server Name* to `<MCP_HOST>`, and point *CA pool* at `labsight-mcp-root.crt`.
2. **Cloudflare WAF custom rule**: block when `http.host eq "mcp.example.com" and not ip.src in { <Anthropic outbound ranges> }`. Take the ranges from [Anthropic's IP address list](https://docs.claude.com/en/api/ip-addresses) when you create the rule, and add a rate-limiting rule for the hostname.
3. **Bearer token**: add the connector with URL `https://mcp.example.com/mcp`, then add `Authorization: Bearer <MCP_TOKEN>` as a request header in its settings.

Once added on the web, the connector also works in the Claude mobile apps.

### 4. Optional: audit trail in Labsight

Labsight 1.8+ has an **MCP** page: server status, calls per day and per tool, the last 20 calls and failed logins, with alerts if the server goes down or tokens keep failing. It reads `GET /stats` over the Docker network with a separate token:

```bash
# on the Docker host, in labsight-mcp's folder: create the token without printing it
grep -q '^MCP_STATS_TOKEN=' .env || echo "MCP_STATS_TOKEN=$(openssl rand -base64 36 | tr -d '/+=' | cut -c1-48)" >> .env
docker compose up -d
```
Copy the same `MCP_STATS_TOKEN=` line into Labsight's `.env` and add `mcp: {url: http://mcp:8765, token: ${MCP_STATS_TOKEN}}` to its `config.yaml` (see Labsight's README → MCP).

### Without Docker

```bash
pip install git+https://github.com/ojplayerone/labsight-mcp
LABSIGHT_URL=http://labsight:8000 LABSIGHT_API_TOKEN=... labsight-mcp --stdio    # local stdio client
LABSIGHT_URL=... LABSIGHT_API_TOKEN=... MCP_TOKEN=... MCP_ALLOWED_HOSTS=host:8765 labsight-mcp   # HTTP
```

## Update

```bash
git pull && docker compose pull && docker compose up -d
```

## Develop

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && pytest -q
```

`tests/summary.json` is a real `/api/v1/summary` response from Labsight's demo mode.

## License

MIT
