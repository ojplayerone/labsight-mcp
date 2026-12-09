# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-09

### Added
- Read-only MCP server for [Labsight](https://github.com/ojplayerone/labsight) 1.6.0+ with ten tools: `lab_overview`, `list_alerts`, `compute_status`, `backup_status`, `container_status`, `network_status`, `website_status`, `pending_updates`, `service_status`, `github_status`.
- Streamable HTTP (stateless, JSON responses) with bearer-token auth, Host allowlist, browser-Origin refusal, failure delay and limit; stdio mode for local clients.
- Docker image (non-root, read-only) and compose file with a Caddy sidecar that serves HTTPS on 8444 and proxies `/mcp` only.
- CI: ruff, pytest, gitleaks over the full history, Docker build with a hardened-container health check. Release workflow publishes `ghcr.io/ojplayerone/labsight-mcp` with build provenance.
