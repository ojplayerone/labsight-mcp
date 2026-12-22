"""Reads the lab summary from Labsight's read-only API (GET /api/v1/summary).

The response is cached for a few seconds so a burst of tool calls makes one request.
Errors are reduced to a short message: no headers, tokens or response bodies leak into
what the AI assistant sees.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

MAX_BYTES = 2 * 1024 * 1024  # a lab summary is a few KB; anything bigger is refused
DETAIL_PATHS = (  # read-only, Labsight 1.18.0+ (topology 1.23.0+, history and events 2.0.0+)
    "/api/v1/task-log",
    "/api/v1/network-events",
    "/api/v1/topology",
    "/api/v1/history/metrics",
    "/api/v1/history",
    "/api/v1/events",
)


class LabsightError(Exception):
    """Labsight could not be read. The message is safe to show."""


class LabsightClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        cache_seconds: float = 15,
        timeout: float = 20,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not url:
            raise ValueError("LABSIGHT_URL is not set")
        if len(token) < 32:
            raise ValueError("LABSIGHT_API_TOKEN is missing or shorter than 32 characters")
        self._base = url.rstrip("/")
        self._url = self._base + "/api/v1/summary"
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "labsight-mcp"}
        self._cache_seconds = cache_seconds
        self._timeout = timeout
        self._transport = transport
        self._cached: dict[str, Any] | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()

    async def summary(self) -> dict[str, Any]:
        async with self._lock:
            if self._cached is not None and time.monotonic() - self._cached_at < self._cache_seconds:
                return self._cached
            data = await self._fetch()
            self._cached, self._cached_at = data, time.monotonic()
            return data

    async def detail(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """One of Labsight's on-demand detail endpoints (task log, network events, topology). Not cached."""
        if path not in DETAIL_PATHS:
            raise LabsightError("unknown detail endpoint")
        return await self._fetch(self._base + path, params, detail=True)

    async def _fetch(
        self, url: str | None = None, params: dict[str, Any] | None = None, detail: bool = False
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as http:
                resp = await http.get(url or self._url, headers=self._headers, params=params)
        except httpx.TimeoutException:
            raise LabsightError("Labsight did not answer in time") from None
        except httpx.HTTPError as exc:
            raise LabsightError(f"cannot reach Labsight ({type(exc).__name__})") from None
        if resp.status_code == 401:
            raise LabsightError("Labsight refused the API token (check LABSIGHT_API_TOKEN / DASH_API_TOKEN)")
        if resp.status_code == 403:
            raise LabsightError("Labsight refused this address (check api.from in Labsight's config.yaml)")
        if resp.status_code == 404:
            if detail:
                raise LabsightError(
                    "Labsight doesn't offer this (needs Labsight 1.18.0+ with the source "
                    "configured; topology needs 1.23.0+; history and events need 2.0.0+; network events also "
                    "need api.network_events: true)"
                )
            raise LabsightError("Labsight's API is off or too old (needs Labsight 1.6.0+ and DASH_API_TOKEN)")
        if detail and resp.status_code in (400, 502):
            try:
                msg = str(resp.json().get("detail", ""))[:200]
            except ValueError:
                msg = ""
            raise LabsightError(msg or f"Labsight answered HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise LabsightError(f"Labsight answered HTTP {resp.status_code}")
        if len(resp.content) > MAX_BYTES:
            raise LabsightError("Labsight's answer is unexpectedly large")
        try:
            data = resp.json()
        except ValueError:
            raise LabsightError("Labsight's answer is not JSON") from None
        if not isinstance(data, dict):
            raise LabsightError("Labsight's answer has an unexpected shape")
        return data
