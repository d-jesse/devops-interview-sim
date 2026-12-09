"""Grade the answers that were accepted while the grading model was
unreachable.

The grader runs on separate hardware and is the one part of this system
that goes away on its own. Rather than turn people away when it does,
the app keeps their answers and this worker grades them once the model
is reachable again, through the same single-file line as live answers.
"""

import asyncio
import logging

import httpx

from app.grader_health import grader_health
from app.grading import grade_answer
from app.grading_queue import QueueFull, grading_queue
from app.interviews import (
    InterviewError,
    complete_pending,
    count_pending_try,
    next_pending,
)
from app.metrics import GRADING_REQUESTS

logger = logging.getLogger("devops-interview-sim")

CHECK_EVERY_SECONDS = 30


async def drain_pending(limit: int = 50) -> int:
    """Grade waiting answers, oldest first, until there are none, the
    grader goes away again, or `limit` is reached. Returns how many were
    graded."""
    graded = 0
    while graded < limit:
        if not await grader_health.is_up():
            break
        job = next_pending()
        if job is None:
            break
        # Counted before the call, so an answer that crashes the grader
        # every time cannot be retried forever.
        count_pending_try(job["interview_id"], job["position"])
        try:
            async with grading_queue.slot(f"deferred:{job['interview_id']}:{job['position']}"):
                result = await grade_answer(job["question"], job["answer"])
        except QueueFull:
            # Live answers come first; try again on the next pass.
            break
        except (httpx.ConnectError, httpx.ConnectTimeout):
            grader_health.mark(False)
            break
        except Exception as exc:
            logger.error("Deferred grading failed for question_id=%s: %s", job["question"]["id"], exc)
            continue
        try:
            complete_pending(job["interview_id"], job["position"], job["answer"], result)
        except InterviewError:
            # The interview was deleted while its answer was being graded.
            continue
        GRADING_REQUESTS.labels("deferred_graded").inc()
        graded += 1
    return graded


async def deferred_grading_loop() -> None:
    while True:
        await asyncio.sleep(CHECK_EVERY_SECONDS)
        try:
            await drain_pending()
        except Exception:
            logger.exception("Deferred grading pass failed")
