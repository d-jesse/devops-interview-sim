import asyncio
import time
from contextlib import asynccontextmanager

from app.config import settings
from app.metrics import GRADING_IN_FLIGHT, GRADING_QUEUE_WAIT, GRADING_WAITING


class QueueFull(Exception):
    pass


class GradingQueue:
    """Admission control in front of the grading model.

    The model runs on one machine and grades one answer at a time, so
    without this every extra request just piles up behind a 180s HTTP
    timeout with no feedback. Here they wait in a FIFO line of bounded
    length, each can ask for its position, and anything past the limit
    is turned away immediately instead of timing out minutes later.

    In-process state is enough because the app runs as a single uvicorn
    worker; more workers would need this moved to a shared store.
    """

    def __init__(self) -> None:
        self._waiting: list[str] = []
        self._in_flight = 0
        self._slots: asyncio.Semaphore | None = None

    def reset(self) -> None:
        self.__init__()

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    @property
    def in_flight(self) -> int:
        return self._in_flight

    def position(self, ticket: str) -> int:
        """1-based place in line, or 0 if not waiting (being graded,
        finished, or unknown)."""
        try:
            return self._waiting.index(ticket) + 1
        except ValueError:
            return 0

    @asynccontextmanager
    async def slot(self, ticket: str):
        if self._slots is None:
            self._slots = asyncio.Semaphore(settings.grading_concurrency)
        if len(self._waiting) >= settings.grading_max_waiting:
            raise QueueFull()

        self._waiting.append(ticket)
        GRADING_WAITING.set(len(self._waiting))
        queued_at = time.monotonic()
        try:
            # asyncio.Semaphore wakes waiters in the order they arrived.
            await self._slots.acquire()
        finally:
            self._waiting.remove(ticket)
            GRADING_WAITING.set(len(self._waiting))
        GRADING_QUEUE_WAIT.observe(time.monotonic() - queued_at)

        self._in_flight += 1
        GRADING_IN_FLIGHT.set(self._in_flight)
        try:
            yield
        finally:
            self._in_flight -= 1
            GRADING_IN_FLIGHT.set(self._in_flight)
            self._slots.release()


grading_queue = GradingQueue()
