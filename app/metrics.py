import time

from prometheus_client import Counter, Gauge, Histogram
from starlette.routing import Match

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled", ["method", "path", "status"]
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "HTTP request latency", ["method", "path"]
)

# kind: questions | review | scenario
INTERVIEWS_STARTED = Counter("interviews_started_total", "Interviews started, by kind", ["kind"])
# outcome: ok | error | offline | busy
GRADING_REQUESTS = Counter("grading_requests_total", "Grading requests by outcome", ["outcome"])
# Buckets sized for a local LLM: a grade takes seconds to minutes, not
# milliseconds, so the default web-request buckets would put everything
# in +Inf.
GRADING_DURATION = Histogram(
    "grading_duration_seconds",
    "Time the grading model took to grade one answer",
    buckets=(2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180),
)
GRADING_QUEUE_WAIT = Histogram(
    "grading_queue_wait_seconds",
    "Time an answer waited for a free grading slot",
    buckets=(0.1, 1, 5, 10, 20, 30, 60, 120, 300),
)
GRADING_WAITING = Gauge("grading_queue_waiting", "Answers waiting for a grading slot")
GRADING_IN_FLIGHT = Gauge("grading_in_flight", "Answers being graded right now")
GRADER_UP = Gauge("grader_up", "1 if the grading backend answered its last probe, else 0")
PENDING_ANSWERS = Gauge(
    "grading_pending_answers", "Answers accepted during a grader outage and still waiting to be graded"
)
FAILED_ANSWERS = Gauge(
    "grading_abandoned_answers", "Waiting answers the grader failed on too many times to retry"
)


def _path_label(scope) -> str:
    """The route template, never the raw URL: a label per distinct URL
    would let anyone requesting random paths create unbounded series."""
    for route in scope["app"].router.routes:
        match, _ = route.matches(scope)
        if match == Match.FULL:
            path = getattr(route, "path", "")
            # The catch-all static mount has an empty path.
            return path or "static"
    return "unmatched"


class MetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/metrics":
            await self.app(scope, receive, send)
            return

        status = 500
        start = time.monotonic()

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path = _path_label(scope)
            HTTP_REQUESTS.labels(scope["method"], path, str(status)).inc()
            HTTP_DURATION.labels(scope["method"], path).observe(time.monotonic() - start)
