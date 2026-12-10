"""In-memory audit trail: which tools were called, when, and whether they worked.

Kept deliberately small and boring:
- Recorded per call: time, tool name, ok/error, duration. Never the arguments or what was returned.
- Failed bearer-token attempts are counted (time only; the client address goes to the log, not here).
- Last 200 calls and 14 days of daily counts. Nothing is written to disk: a restart starts empty.

Labsight reads it from GET /stats on the internal port (own token, never proxied by Caddy).
"""

from __future__ import annotations

import time
from collections import Counter, deque
from datetime import UTC, datetime

RECENT = 200
DAYS = 14


class Audit:
    def __init__(self) -> None:
        self.started = time.time()
        self.calls: deque[dict] = deque(maxlen=RECENT)
        self.per_tool: Counter[str] = Counter()
        self.per_day: Counter[str] = Counter()
        self.errors = 0
        self.auth_failures: deque[float] = deque(maxlen=1000)
        self.auth_failures_total = 0

    def call(self, tool: str, ok: bool, ms: float) -> None:
        now = time.time()
        self.calls.append({"t": round(now, 1), "tool": tool, "ok": ok, "ms": round(ms)})
        self.per_tool[tool] += 1
        day = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
        self.per_day[day] += 1
        for old in sorted(self.per_day)[:-DAYS]:
            del self.per_day[old]
        if not ok:
            self.errors += 1

    def auth_failed(self) -> None:
        self.auth_failures.append(time.time())
        self.auth_failures_total += 1

    def stats(self, version: str, recent: int = 20) -> dict:
        now = time.time()
        fails = list(self.auth_failures)
        return {
            "version": version,
            "started": round(self.started),
            "uptime_seconds": round(now - self.started),
            "calls_total": sum(self.per_tool.values()),
            "errors_total": self.errors,
            "per_tool": dict(self.per_tool.most_common()),
            "per_day": dict(sorted(self.per_day.items())),
            "recent": list(self.calls)[-recent:][::-1],
            "auth_failures": {
                "total": self.auth_failures_total,
                "last_hour": sum(1 for t in fails if now - t <= 3600),
                "last_24h": sum(1 for t in fails if now - t <= 86400),
                "last_at": round(fails[-1]) if fails else None,
            },
        }
