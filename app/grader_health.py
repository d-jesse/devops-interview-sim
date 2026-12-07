import asyncio
import logging
import time

import httpx

from app.config import settings
from app.db import get_connection
from app.metrics import GRADER_UP

logger = logging.getLogger("devops-interview-sim")

PROBE_TIMEOUT_SECONDS = 4
HISTORY_RETENTION_DAYS = 30


class GraderHealth:
    """Last known reachability of the grading backend.

    The backend is a single machine reached over Tailscale, so it can be
    asleep or offline while the app itself is fine. Knowing that up front
    lets /api/grade refuse in milliseconds with a clear message instead
    of holding the visitor for a connection timeout.
    """

    def __init__(self) -> None:
        self.up: bool | None = None
        self._checked_at = 0.0
        self._probe_lock: asyncio.Lock | None = None

    def reset(self) -> None:
        self.__init__()

    def mark(self, up: bool) -> None:
        self.up = up
        self._checked_at = time.monotonic()
        GRADER_UP.set(1 if up else 0)

    async def probe(self) -> tuple[bool, int]:
        """Ask the backend directly. Returns (reachable, latency_ms)."""
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(
                base_url=settings.ollama_base_url, timeout=PROBE_TIMEOUT_SECONDS
            ) as client:
                resp = await client.get("/v1/models")
                resp.raise_for_status()
            up = True
        except Exception as exc:
            logger.warning("Grading backend unreachable: %s", exc)
            up = False
        self.mark(up)
        return up, int((time.monotonic() - start) * 1000)

    async def is_up(self, max_age: float = 20) -> bool:
        """Cached answer if it is fresh enough, otherwise probe. Concurrent
        callers share one probe rather than each opening a connection."""
        if self._probe_lock is None:
            self._probe_lock = asyncio.Lock()
        async with self._probe_lock:
            if self.up is None or time.monotonic() - self._checked_at > max_age:
                await self.probe()
        return bool(self.up)


grader_health = GraderHealth()


def record_check(up: bool, latency_ms: int) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO grader_checks (ok, latency_ms) VALUES (?, ?)", (int(up), latency_ms)
        )
        conn.execute(
            "DELETE FROM grader_checks WHERE checked_at < datetime('now', ?)",
            (f"-{HISTORY_RETENTION_DAYS} days",),
        )
        conn.commit()
    finally:
        conn.close()


def availability_history() -> dict:
    """Hourly buckets for the last 24h plus rolled-up percentages, for
    the public status page. Hours with no checks are returned with
    checks=0 so the page can show them as 'no data' rather than 'up'."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT strftime('%Y-%m-%dT%H:00:00Z', checked_at) AS hour,
                      COUNT(*) AS checks, SUM(ok) AS ok
               FROM grader_checks
               WHERE checked_at >= datetime('now', '-24 hours')
               GROUP BY hour"""
        ).fetchall()
        by_hour = {r["hour"]: r for r in rows}
        hours = [
            r["hour"]
            for r in conn.execute(
                """WITH RECURSIVE n(i) AS (SELECT 23 UNION ALL SELECT i - 1 FROM n WHERE i > 0)
                   SELECT strftime('%Y-%m-%dT%H:00:00Z', datetime('now', '-' || i || ' hours')) AS hour
                   FROM n"""
            ).fetchall()
        ]

        def uptime(window: str) -> float | None:
            row = conn.execute(
                "SELECT COUNT(*) AS checks, SUM(ok) AS ok FROM grader_checks "
                "WHERE checked_at >= datetime('now', ?)",
                (window,),
            ).fetchone()
            if not row["checks"]:
                return None
            return round(100 * row["ok"] / row["checks"], 2)

        return {
            "hours": [
                {
                    "hour": hour,
                    "checks": by_hour[hour]["checks"] if hour in by_hour else 0,
                    "ok": by_hour[hour]["ok"] if hour in by_hour else 0,
                }
                for hour in hours
            ],
            "uptime_24h": uptime("-24 hours"),
            "uptime_7d": uptime("-7 days"),
        }
    finally:
        conn.close()


async def monitor_loop() -> None:
    """Background probe that keeps the cached state fresh and records the
    history the status page draws."""
    while True:
        try:
            up, latency_ms = await grader_health.probe()
            record_check(up, latency_ms)
        except Exception:
            logger.exception("Grader health check failed to record")
        await asyncio.sleep(settings.grader_probe_interval_seconds)
