"""Streamable-HTTP transport with a bearer token in front of everything except /healthz.

Checks, in order:
1. /healthz answers "ok" (no details) for container health checks.
2. Too many failed tokens in the last minute: 429 for everyone until it calms down.
3. Authorization: Bearer <MCP_TOKEN>, compared in constant time. Wrong or missing: 401 after a delay.
4. Host header must be one of MCP_ALLOWED_HOSTS (DNS-rebinding protection, done by the MCP SDK).

GET /stats (audit counts for Labsight) needs its own token, MCP_STATS_TOKEN, and answers 404 without one.
Caddy proxies /mcp only, so /stats is reachable only from the Docker networks.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from collections import deque

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .audit import Audit

log = logging.getLogger("labsight_mcp")

FAIL_WINDOW = 60.0
FAIL_LIMIT = 20


async def _send_json(send: Send, status: int, body: bytes, extra: list[tuple[bytes, bytes]] | None = None) -> None:
    headers = [
        (b"content-type", b"application/json"),
        (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
    ] + (extra or [])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class BearerAuth:
    def __init__(self, app: ASGIApp, token: str, audit: Audit | None = None, stats_token: str = "") -> None:
        if len(token) < 32:
            raise ValueError("MCP_TOKEN is missing or shorter than 32 characters")
        if stats_token and (len(stats_token) < 32 or stats_token == token):
            raise ValueError("MCP_STATS_TOKEN must be 32+ characters and different from MCP_TOKEN")
        self.app = app
        self._expected = f"Bearer {token}".encode()
        self._stats = f"Bearer {stats_token}".encode() if stats_token else b""
        self.audit = audit or Audit()
        self._failures: deque[float] = deque()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("path") == "/healthz":
            await _send_json(send, 200, b'{"status":"ok"}')
            return
        now = time.monotonic()
        while self._failures and now - self._failures[0] > FAIL_WINDOW:
            self._failures.popleft()
        if len(self._failures) >= FAIL_LIMIT:
            await _send_json(
                send, 429, b'{"error":"too many failed attempts, try again later"}', [(b"retry-after", b"60")]
            )
            return
        sent = b""
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                sent = value
                break
        if scope.get("path") == "/stats":
            await self._stats_endpoint(scope, send, sent, now)
            return
        if not hmac.compare_digest(sent, self._expected):
            self._failures.append(now)
            self.audit.auth_failed()
            client = (scope.get("client") or ("?",))[0]
            log.warning("rejected request with a %s token from %s", "wrong" if sent else "missing", client)
            await asyncio.sleep(0.5)
            await _send_json(
                send, 401, b'{"error":"unauthorized"}', [(b"www-authenticate", b'Bearer realm="labsight-mcp"')]
            )
            return
        await self.app(scope, receive, send)

    async def _stats_endpoint(self, scope: Scope, send: Send, sent: bytes, now: float) -> None:
        if not self._stats:
            await _send_json(send, 404, b'{"error":"not found"}')
            return
        if not hmac.compare_digest(sent, self._stats):
            self._failures.append(now)
            self.audit.auth_failed()
            log.warning("rejected /stats request from %s", (scope.get("client") or ("?",))[0])
            await asyncio.sleep(0.5)
            await _send_json(send, 401, b'{"error":"unauthorized"}')
            return
        if scope.get("method") != "GET":
            await _send_json(send, 405, b'{"error":"method not allowed"}', [(b"allow", b"GET")])
            return
        await _send_json(send, 200, json.dumps(self.audit.stats(__version__)).encode())


def build_app(
    server: MCPServer, token: str, allowed_hosts: list[str], audit: Audit | None = None, stats_token: str = ""
) -> ASGIApp:
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=[],  # browsers never need to call this; any Origin header is refused
    )
    inner = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=security,
        max_request_body_size=64 * 1024,
    )
    return BearerAuth(inner, token, audit, stats_token)
