"""Streamable-HTTP transport with a bearer token in front of everything except /healthz.

Checks, in order:
1. /healthz answers "ok" (no details) for container health checks.
2. Too many failed tokens in the last minute: 429 for everyone until it calms down.
3. Authorization: Bearer <MCP_TOKEN>, compared in constant time. Wrong or missing: 401 after a delay.
4. Host header must be one of MCP_ALLOWED_HOSTS (DNS-rebinding protection, done by the MCP SDK).
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from collections import deque

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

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
    def __init__(self, app: ASGIApp, token: str) -> None:
        if len(token) < 32:
            raise ValueError("MCP_TOKEN is missing or shorter than 32 characters")
        self.app = app
        self._expected = f"Bearer {token}".encode()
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
        if not hmac.compare_digest(sent, self._expected):
            self._failures.append(now)
            client = (scope.get("client") or ("?",))[0]
            log.warning("rejected request with a %s token from %s", "wrong" if sent else "missing", client)
            await asyncio.sleep(0.5)
            await _send_json(
                send, 401, b'{"error":"unauthorized"}', [(b"www-authenticate", b'Bearer realm="labsight-mcp"')]
            )
            return
        await self.app(scope, receive, send)


def build_app(server: MCPServer, token: str, allowed_hosts: list[str]) -> ASGIApp:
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
    return BearerAuth(inner, token)
