"""Server-side record of an interview in progress.

The browser is dealt a set of questions and refers to them only by
position (first, second, ...) within its own interview. Two things follow
from that:

- Bank question ids never reach a browser, so nothing a visitor sees
  hints at how the bank is numbered.
- Scores are written down here, at the moment the grader returns them.
  Saving an interview to history copies from this record, so a saved
  score is always one the grader actually gave.
"""

import json
import secrets
import time

from app.attempts import save_attempt
from app.auth import purge_expired_sessions
from app.db import get_connection
from app.question_bank import find_question

# Unsaved interviews (and the answers typed into them) are kept only long
# enough to finish and save, then deleted.
RETENTION_HOURS = 48
_PURGE_EVERY_SECONDS = 3600
_last_purge = 0.0


class InterviewError(Exception):
    """The interview does not exist, is not this visitor's, or the
    position asked for is outside it. Reported to the client as a 404."""


def create_interview(user_id: int | None, question_ids: list[str]) -> str:
    _purge_if_due()
    interview_id = secrets.token_urlsafe(16)
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO interviews (id, user_id, question_ids_json) VALUES (?, ?, ?)",
            (interview_id, user_id, json.dumps(question_ids)),
        )
        conn.commit()
    finally:
        conn.close()
    return interview_id


def _load(conn, interview_id: str) -> dict:
    row = conn.execute(
        "SELECT id, user_id, question_ids_json, attempt_id FROM interviews WHERE id = ?",
        (interview_id,),
    ).fetchone()
    if row is None:
        raise InterviewError("Unknown interview")
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "question_ids": json.loads(row["question_ids_json"]),
        "attempt_id": row["attempt_id"],
    }


def question_at(interview_id: str, position: int) -> dict:
    """The full question (rubric and reference answer included) dealt at
    this position. For the grader only, never for a response body."""
    conn = get_connection()
    try:
        interview = _load(conn, interview_id)
    finally:
        conn.close()
    if not 0 <= position < len(interview["question_ids"]):
        raise InterviewError("No such question in this interview")
    question = find_question(interview["question_ids"][position])
    if question is None:
        # The bank was edited underneath a running interview.
        raise InterviewError("That question is no longer available")
    return question


def recorded_grade(interview_id: str, position: int) -> dict | None:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT result_json FROM interview_grades WHERE interview_id = ? AND position = ?",
            (interview_id, position),
        ).fetchone()
    finally:
        conn.close()
    return json.loads(row["result_json"]) if row else None


def record_grade(interview_id: str, position: int, answer: str, result: dict) -> None:
    """First grade wins: once a question has a score it cannot be
    re-submitted for a better one."""
    conn = get_connection()
    try:
        conn.execute(
            """INSERT OR IGNORE INTO interview_grades (interview_id, position, answer, result_json)
               VALUES (?, ?, ?, ?)""",
            (interview_id, position, answer, json.dumps(result)),
        )
        conn.commit()
    finally:
        conn.close()


def save_to_history(interview_id: str, user_id: int, grading_mode: str) -> int:
    """Copy this interview's graded answers into the user's history and
    return the attempt id. Saving twice returns the same attempt."""
    conn = get_connection()
    try:
        interview = _load(conn, interview_id)
        if interview["user_id"] not in (None, user_id):
            raise InterviewError("Unknown interview")
        if interview["attempt_id"] is not None:
            return interview["attempt_id"]
        rows = conn.execute(
            "SELECT position, answer, result_json FROM interview_grades WHERE interview_id = ? ORDER BY position",
            (interview_id,),
        ).fetchall()
    finally:
        conn.close()

    questions = []
    model = "unknown"
    for row in rows:
        question = find_question(interview["question_ids"][row["position"]])
        if question is None:
            continue
        result = json.loads(row["result_json"])
        # A skipped question was never sent to a model.
        model = result.get("meta", {}).get("model") or model
        questions.append(
            {
                # Kept for the server's own use (finding questions to
                # review); removed before history is sent to a browser.
                "question_id": question["id"],
                "category": question["category"],
                "category_id": question["category_id"],
                "prompt": question["prompt"],
                "answer": row["answer"],
                "score": result["score"],
                "verdict": result.get("verdict") or None,
                "strengths": result.get("strengths", []),
                "gaps": result.get("gaps", []),
                "feedback": result.get("feedback", ""),
            }
        )
    if not questions:
        raise ValueError("Nothing graded yet")

    avg = sum(q["score"] for q in questions) / len(questions)
    attempt_id = save_attempt(
        user_id, len(interview["question_ids"]), model, grading_mode, round(avg, 2), questions
    )

    conn = get_connection()
    try:
        conn.execute(
            "UPDATE interviews SET attempt_id = ?, user_id = ? WHERE id = ?",
            (attempt_id, user_id, interview_id),
        )
        conn.commit()
    finally:
        conn.close()
    return attempt_id


def purge_stale() -> None:
    """Delete interviews past retention. Saved ones have already been
    copied into `attempts`, so nothing a user can see is lost."""
    cutoff = f"-{RETENTION_HOURS} hours"
    conn = get_connection()
    try:
        conn.execute("DELETE FROM interviews WHERE created_at < datetime('now', ?)", (cutoff,))
        conn.commit()
    finally:
        conn.close()


def _purge_if_due() -> None:
    global _last_purge
    if time.monotonic() - _last_purge >= _PURGE_EVERY_SECONDS:
        _last_purge = time.monotonic()
        purge_stale()
        purge_expired_sessions()
