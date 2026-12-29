# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]
### Fixed
- The local certificate is valid for six days instead of 12 hours. After a renewal, a browser could show a date error for a moment. Only `deploy/Caddyfile` changes: `git pull`, then `docker compose up -d --force-recreate caddy`. The root certificate on your devices stays the same.

## [0.8.1] - 2026-12-28
### Changed
- MCP Python SDK 2.3.0 → 2.4.1, container image on Python 3.15. No change in the tools.
- Releases build the image once. Creating a release on GitHub made both a tag and a "release published" event, and each started a build of the same commit; only the tag starts one now.
- CI no longer runs again on version tags: the commit was already tested on its branch and on `main`.

## [0.8.0] - 2026-12-22
### Added
- `history_metrics`, `history` and `events` tools for Labsight 2.0.0's history: "when did this start?", "how fast is the datastore growing?", "what else happened at 18:13?".
  - `history` returns statistics per metric (first, last, average, min/max with times, change, trend per day and, for a rising percentage, a straight-line "days until 100 %") plus up to 200 evenly spread points, so a long range doesn't flood the conversation. `end_hours_ago` looks at an earlier window.
  - `events` can filter by kind and text. Network and security events only appear when Labsight's machine API allows them.
  - Older Labsight versions get a clear "needs Labsight 2.0.0+" message.

### Changed
- Releases: pushing a version tag (`v1.2.3`) builds the image and then creates the GitHub release from that version's CHANGELOG section. A tag with a hyphen (`v1.2.3-rc1`) is a prerelease and doesn't move `latest`. Publishing a release by hand still works.
- CI runs on every branch push, so changes are tested before they are merged; merged branches are deleted automatically.

## [0.7.0] - 2026-12-21

### Added
- `topology` tool (needs Labsight 1.23.0+): one layer of the lab map per call. `network` (devices, ports, speeds, PoE, blocked or slow links), `compute`, `storage` or `power`. For questions like "what goes down if this switch fails?". Names only, no addresses; phones, cameras and other clients are just a count per device.

## [0.6.0] - 2026-12-20

### Added
- Diagnostic tools (need Labsight 1.18.0+): `ha_status` (HA manager, resources, rules), `replication_status` (every job with timing and last error), `recent_tasks` (last 24 h with `upid`), `task_log` (status and last lines of one task), `network_events` (UniFi event log by name: Wi-Fi connects, drops, roams, wired port changes; off unless Labsight's `api.network_events` is on).
- All of them are read-only and audited like the other tools; nothing new can change the lab.

### Changed
- `compute_status` stays compact: the new HA, replication and task detail have their own tools.

## [0.5.0] - 2026-12-12

### Changed
- `backup_status` also lists the Proxmox snapshots with their age in days (Labsight 1.12.0+).
- `compute_status` documents the new per-guest CPU %, memory % and disk/network rates from Labsight 1.12.0.

## [0.4.0] - 2026-12-11

### Changed
- `disk_health` now also covers the UniFi Drive NAS (Labsight 1.11.0+): pool status, RAID redundancy, SSD cache, scrub, and every bay and cache slot with health, temperature, bad sectors and risk reasons. Proxmox disks moved to `proxmox_disks`; NAS data is under `unas`. `only_problems` applies to both.

## [0.3.0] - 2026-12-11

### Added
- `disk_health` tool: S.M.A.R.T. of the Proxmox nodes' physical disks (health, life used, temperature, power-on hours, unsafe shutdowns, errors), with an `only_problems` filter. Uses the `disks` section of Labsight 1.9.0+'s summary; older Labsight answers "not available". No serial numbers or device paths.

## [0.2.0] - 2026-12-10

### Added
- **Audit trail** in memory: each tool call's time, tool name, ok/error and duration (never arguments or results), the last 200 calls and 14 days of daily counts, and failed token attempts.
- `GET /stats` for Labsight's MCP page (Labsight 1.8+). Off unless `MCP_STATS_TOKEN` is set; needs that token (32+ characters, must differ from `MCP_TOKEN`); not proxied by Caddy, so only reachable on the Docker networks.

## [0.1.0] - 2026-12-09

### Added
- Read-only MCP server for [Labsight](https://github.com/ojplayerone/labsight) 1.6.0+ with ten tools: `lab_overview`, `list_alerts`, `compute_status`, `backup_status`, `container_status`, `network_status`, `website_status`, `pending_updates`, `service_status`, `github_status`.
- Streamable HTTP (stateless, JSON responses) with bearer-token auth, Host allowlist, browser-Origin refusal, failure delay and limit; stdio mode for local clients.
- Docker image (non-root, read-only) and compose file with a Caddy sidecar that serves HTTPS on 8444 and proxies `/mcp` only.
- CI: ruff, pytest, gitleaks over the full history, Docker build with a hardened-container health check. Release workflow publishes `ghcr.io/ojplayerone/labsight-mcp` with build provenance.
