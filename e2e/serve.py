"""The real app, for browser tests: a throwaway database, the sample
question bank, and a stand-in for the grading model.

Everything except the model is the production code path. The stand-in
answers quickly and gives a score that depends only on the answer text,
so tests can predict it: an answer containing "strong" scores 9, one
containing "weak" scores 2, anything else 5.

    python e2e/serve.py          # http://127.0.0.1:8011
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["DB_PATH"] = str(Path(tempfile.mkdtemp()) / "e2e.db")
os.environ["QUESTION_BANK_PATH"] = str(ROOT / "tests" / "fixtures" / "question_bank.sample.json")
os.environ["SCENARIO_BANK_PATH"] = str(ROOT / "tests" / "fixtures" / "scenarios.sample.json")
os.environ["OLLAMA_BASE_URL"] = "http://127.0.0.1:1"
os.environ["ADMIN_EMAIL"] = "admin@e2e.test"
os.environ["ADMIN_PASSWORD"] = "e2e-admin-password"
os.environ["SESSION_COOKIE_SECURE"] = "false"
os.environ["GRADER_PROBE_INTERVAL_SECONDS"] = "0"

import uvicorn  # noqa: E402

import app.deferred as deferred  # noqa: E402
import app.main as main  # noqa: E402


async def fake_grade_answer(question: dict, answer: str) -> dict:
    # E2E_GRADE_SECONDS stretches this for load tests (ops/loadtest).
    await asyncio.sleep(float(os.environ.get("E2E_GRADE_SECONDS", "0.2")))
    score = 9 if "strong" in answer else 2 if "weak" in answer else 5
    return {
        "score": score,
        "verdict": "Strong answer" if score >= 8 else "Missing key depth",
        "strengths": ["Named the right tool"],
        "gaps": ["Did not say how to verify the result"],
        "feedback": "Add the exact commands you would run.",
        "follow_up": "" if score >= 8 else "How would you confirm that it worked?",
        "meta": {"model": "stand-in-model", "duration_ms": 200},
    }


# E2E_GRADER=offline starts the app believing the grading machine is
# unreachable, to test what visitors see during an outage.
GRADER_UP = os.environ.get("E2E_GRADER", "online") != "offline"


async def always_up(*args, **kwargs) -> bool:
    return GRADER_UP




async def fake_grade_follow_up(question: dict, first_result: dict, answer: str) -> dict:
    result = await fake_grade_answer(question, answer)
    return {**result, "follow_up": ""}


main.grade_answer = fake_grade_answer
deferred.grade_answer = fake_grade_answer
main.grade_follow_up = fake_grade_follow_up
# Every test comes from one address; the per-address limits are covered
# by the unit tests and would only make these flaky.
main.limiter.enabled = False
main.grader_health.is_up = always_up

# Test-only controls, present only in this harness: take the grading
# machine away and bring it back, and run one pass of the worker that
# grades answers accepted during an outage (its timer is off here).
@main.app.post("/__e2e__/grader/{state}")
async def set_grader(state: str) -> dict:
    global GRADER_UP
    GRADER_UP = state == "online"
    return {"up": GRADER_UP}


@main.app.post("/__e2e__/drain")
async def drain() -> dict:
    return {"graded": await deferred.drain_pending()}


# The app's catch-all static mount is registered first and would swallow
# these, so move them ahead of it.
for _ in range(2):
    main.app.router.routes.insert(0, main.app.router.routes.pop())


if __name__ == "__main__":
    uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ.get("E2E_PORT", "8011")), log_level="warning")
