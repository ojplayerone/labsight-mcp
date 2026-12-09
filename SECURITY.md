# Security policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report privately through GitHub: **Security** tab → **Report a vulnerability**.
Include the version, what you found, and steps to reproduce. You should get a reply within 7 days.

## Scope and design

labsight-mcp is read-only by design: it has no tools that change anything. Its threat model and the
mitigations for each threat are in the README under "Security model".

By default it is reachable only on your LAN/VPN. If you expose it for Claude's custom connectors,
use all three layers described in the README (tunnel, Cloudflare IP allowlist, bearer token).

## Never commit

`.env`, tokens, the Caddy data volume or its root certificate. `.env` is already in `.gitignore`,
and CI runs gitleaks over the full history.
