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
import sqlite3
import time

from app.attempts import MAX_PENDING_TRIES, save_attempt, update_attempt
from app.auth import purge_expired_sessions
from app.db import get_connection
from app.question_bank import find_question
from app.scenarios import overview, public_stage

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


def _check_owner(interview: dict, user_id: int | None) -> None:
    """An interview started while signed in belongs to that account;
    holding its id is not enough. One started signed out belongs to
    whoever holds the id."""
    if interview["user_id"] is not None and interview["user_id"] != user_id:
        raise InterviewError("Unknown interview")


def question_at(interview_id: str, position: int, user_id: int | None) -> dict:
    """The full question (rubric and reference answer included) dealt at
    this position. For the grader only, never for a response body."""
    conn = get_connection()
    try:
        interview = _load(conn, interview_id)
    finally:
        conn.close()
    _check_owner(interview, user_id)
    if not 0 <= position < len(interview["question_ids"]):
        raise InterviewError("No such question in this interview")
    question = find_question(interview["question_ids"][position])
    if question is None:
        # The bank was edited underneath a running interview.
        raise InterviewError("That question is no longer available")
    # A scenario is answered in order: each part is only reachable once
    # the one before it has been answered.
    if question.get("scenario") and position > 0 and not _answered(interview_id, position - 1):
        raise InterviewError("No such question in this interview")
    return question


def _answered(interview_id: str, position: int) -> bool:
    """Graded, or accepted and waiting for the grader."""
    conn = get_connection()
    try:
        row = conn.execute(
            """SELECT 1 FROM interview_grades WHERE interview_id = ? AND position = ?
               UNION ALL SELECT 1 FROM pending_grades WHERE interview_id = ? AND position = ?""",
            (interview_id, position, interview_id, position),
        ).fetchone()
    finally:
        conn.close()
    return row is not None


def _public_question(question: dict) -> dict:
    if question.get("scenario"):
        return public_stage(question)
    return {"prompt": question["prompt"], "category": question["category"]}


def next_part(interview_id: str, position: int) -> dict | None:
    """In a scenario interview, the part that answering `position` has
    just opened up. None for an ordinary interview (its questions were
    all dealt at the start) and after the last part."""
    conn = get_connection()
    try:
        question_ids = _load(conn, interview_id)["question_ids"]
    finally:
        conn.close()
    if position + 1 >= len(question_ids):
        return None
    upcoming = find_question(question_ids[position + 1])
    if upcoming is None or not upcoming.get("scenario"):
        return None
    return public_stage(upcoming)


def debrief(interview_id: str, position: int) -> str | None:
    """How a scenario ended, if `position` is its last part and the
    scenario has an ending written. Answering the last part is what
    earns it."""
    conn = get_connection()
    try:
        question_ids = _load(conn, interview_id)["question_ids"]
    finally:
        conn.close()
    if position != len(question_ids) - 1:
        return None
    return (find_question(question_ids[position]) or {}).get("debrief") or None


def snapshot(interview_id: str, user_id: int | None) -> dict:
    """What a browser needs to pick an interview back up after a reload:
    the questions it was dealt (prompt and category only) and the stored
    result for each one already graded."""
    conn = get_connection()
    try:
        interview = _load(conn, interview_id)
        _check_owner(interview, user_id)
        rows = conn.execute(
            "SELECT position, result_json FROM interview_grades WHERE interview_id = ?", (interview_id,)
        ).fetchall()
        waiting = conn.execute(
            "SELECT position, attempts FROM pending_grades WHERE interview_id = ? ORDER BY position",
            (interview_id,),
        ).fetchall()
    finally:
        conn.close()

    questions = []
    for question_id in interview["question_ids"]:
        question = find_question(question_id)
        if question is None:
            raise InterviewError("That interview's questions are no longer available")
        questions.append(_public_question(question))
    total = len(questions)
    scenario = overview(interview["question_ids"][0])
    ending = None
    if scenario:
        if len(rows) + len(waiting) >= total:
            ending = (find_question(interview["question_ids"][-1]) or {}).get("debrief") or None
        # Only the parts reached so far: every answered one, plus the one
        # now open.
        questions = questions[: len(rows) + len(waiting) + 1]
    return {
        "questions": questions,
        "total": total,
        "scenario": scenario,
        "debrief": ending,
        "grades": {str(row["position"]): json.loads(row["result_json"]) for row in rows},
        # Answered, accepted, and waiting for the grading model to return.
        "pending": [row["position"] for row in waiting if row["attempts"] < MAX_PENDING_ATTEMPTS],
        # Accepted during an outage, but the grader failed on it every
        # time it was tried. It will not be retried.
        "failed": [row["position"] for row in waiting if row["attempts"] >= MAX_PENDING_ATTEMPTS],
        "saved": interview["attempt_id"] is not None,
    }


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
    re-submitted for a better one. A graded position is never also
    waiting, so any pending copy of the answer goes in the same
    transaction."""
    conn = get_connection()
    try:
        try:
            conn.execute(
                """INSERT OR IGNORE INTO interview_grades (interview_id, position, answer, result_json)
                   VALUES (?, ?, ?, ?)""",
                (interview_id, position, answer, json.dumps(result)),
            )
            conn.execute(
                "DELETE FROM pending_grades WHERE interview_id = ? AND position = ?", (interview_id, position)
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            # OR IGNORE covers a duplicate, not a missing parent row: the
            # interview was deleted (account removed, or purged) while
            # the grader was working.
            raise InterviewError("That interview no longer exists") from exc
    finally:
        conn.close()
    _refresh_saved_attempt(interview_id)


def _refresh_saved_attempt(interview_id: str) -> None:
    """If this interview is already in someone's history, rebuild that
    saved attempt from the current record. History is a copy, and this
    keeps it from going stale when a grade or a follow-up lands after
    the interview was saved."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, user_id, question_ids_json, attempt_id FROM interviews WHERE id = ?", (interview_id,)
        ).fetchone()
        if row is None or row["attempt_id"] is None:
            return
        interview = {"question_ids": json.loads(row["question_ids_json"])}
        rows = _grade_rows(conn, interview_id)
    finally:
        conn.close()
    questions, model, avg = _history_entries(interview, rows)
    update_attempt(row["attempt_id"], model, avg, questions)


def record_follow_up(interview_id: str, position: int, answer: str, result: dict) -> dict:
    """Attach the graded follow-up to the question's record and return
    what is stored. First one wins, as with the main grade."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT result_json FROM interview_grades WHERE interview_id = ? AND position = ?",
            (interview_id, position),
        ).fetchone()
        if row is None:
            raise InterviewError("That interview no longer exists")
        stored = json.loads(row["result_json"])
        if "follow_up_result" not in stored:
            stored["follow_up_result"] = {**result, "answer": answer}
            conn.execute(
                "UPDATE interview_grades SET result_json = ? WHERE interview_id = ? AND position = ?",
                (json.dumps(stored), interview_id, position),
            )
            conn.commit()
    finally:
        conn.close()
    _refresh_saved_attempt(interview_id)
    return stored["follow_up_result"]


def _history_entries(interview: dict, rows) -> tuple[list[dict], str, float | None]:
    """Graded answers in the shape history stores them, with the model
    that graded them and their average."""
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
                "follow_up": _follow_up_for_history(result),
                # Parts of a scenario interview only.
                **(
                    {"scenario": question["scenario"], "update": question["update"], "part": row["position"] + 1}
                    if question.get("scenario")
                    else {}
                ),
                **({"debrief": question["debrief"]} if question.get("debrief") else {}),
            }
        )
    avg = round(sum(q["score"] for q in questions) / len(questions), 2) if questions else None
    return questions, model, avg


def _grade_rows(conn, interview_id: str):
    return conn.execute(
        "SELECT position, answer, result_json FROM interview_grades WHERE interview_id = ? ORDER BY position",
        (interview_id,),
    ).fetchall()


def save_to_history(interview_id: str, user_id: int, grading_mode: str) -> int:
    """Copy this interview's graded answers into the user's history and
    return the attempt id. Saving twice returns the same attempt. Answers
    still waiting for the grader are added to the attempt when they are
    graded (see complete_pending)."""
    conn = get_connection()
    try:
        interview = _load(conn, interview_id)
        _check_owner(interview, user_id)
        if interview["attempt_id"] is not None:
            return interview["attempt_id"]
        rows = _grade_rows(conn, interview_id)
        waiting = conn.execute(
            "SELECT count(*) FROM pending_grades WHERE interview_id = ? AND attempts < ?",
            (interview_id, MAX_PENDING_ATTEMPTS),
        ).fetchone()[0]
    finally:
        conn.close()

    questions, model, avg = _history_entries(interview, rows)
    if not questions and not waiting:
        raise ValueError("Nothing graded yet")
    if overview(interview["question_ids"][0]):
        # A scenario is always graded as it goes, whatever the browser says.
        grading_mode = "live"

    attempt_id = save_attempt(user_id, len(interview["question_ids"]), model, grading_mode, avg, questions)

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


# ---------- answers accepted while the grader was offline ----------

# After this many failed tries an answer is left alone; it is removed with
# its interview at the end of the retention period.
MAX_PENDING_ATTEMPTS = MAX_PENDING_TRIES


def defer_grade(interview_id: str, position: int, answer: str) -> None:
    """Keep an answer to grade later. First one wins, like a grade, and
    a position that already has a grade is never also queued."""
    conn = get_connection()
    try:
        conn.execute(
            """INSERT OR IGNORE INTO pending_grades (interview_id, position, answer)
               SELECT ?, ?, ? WHERE NOT EXISTS (
                   SELECT 1 FROM interview_grades WHERE interview_id = ? AND position = ?)""",
            (interview_id, position, answer, interview_id, position),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise InterviewError("That interview no longer exists") from exc
    finally:
        conn.close()


def is_pending(interview_id: str, position: int) -> bool:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM pending_grades WHERE interview_id = ? AND position = ?", (interview_id, position)
        ).fetchone()
    finally:
        conn.close()
    return row is not None


def pending_counts() -> tuple[int, int]:
    """(still waiting, given up on), for metrics and the admin page."""
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT coalesce(sum(attempts < ?), 0), coalesce(sum(attempts >= ?), 0) FROM pending_grades",
            (MAX_PENDING_ATTEMPTS, MAX_PENDING_ATTEMPTS),
        ).fetchone()
    finally:
        conn.close()
    return row[0], row[1]


def next_pending(skip: set[tuple[str, int]] = frozenset()) -> dict | None:
    """The oldest waiting answer that has not used up its tries and is
    not in `skip`, with the full question it answers. None when there is
    nothing to do."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT p.interview_id, p.position, p.answer, i.question_ids_json
               FROM pending_grades p JOIN interviews i ON i.id = p.interview_id
               WHERE p.attempts < ? ORDER BY p.created_at, p.interview_id, p.position""",
            (MAX_PENDING_ATTEMPTS,),
        ).fetchall()
    finally:
        conn.close()
    for row in rows:
        if (row["interview_id"], row["position"]) in skip:
            continue
        question_ids = json.loads(row["question_ids_json"])
        question = find_question(question_ids[row["position"]]) if row["position"] < len(question_ids) else None
        if question is None:
            # The bank changed underneath it; it can never be graded.
            drop_pending(row["interview_id"], row["position"])
            continue
        return {
            "interview_id": row["interview_id"],
            "position": row["position"],
            "answer": row["answer"],
            "question": question,
        }
    return None


def count_pending_try(interview_id: str, position: int) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE pending_grades SET attempts = attempts + 1 WHERE interview_id = ? AND position = ?",
            (interview_id, position),
        )
        conn.commit()
    finally:
        conn.close()


def drop_pending(interview_id: str, position: int) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "DELETE FROM pending_grades WHERE interview_id = ? AND position = ?", (interview_id, position)
        )
        conn.commit()
    finally:
        conn.close()


def complete_pending(interview_id: str, position: int, answer: str, result: dict) -> None:
    """Record the grade for an answer that was waiting. record_grade
    removes it from the waiting list in the same transaction and brings
    a saved attempt up to date."""
    record_grade(interview_id, position, answer, result)


def _follow_up_for_history(result: dict) -> dict | None:
    """The follow-up exchange, if the candidate answered it. It is shown
    beside the question but does not change the question's score."""
    answered = result.get("follow_up_result")
    if not answered:
        return None
    return {
        "question": result.get("follow_up", ""),
        "answer": answered["answer"],
        "score": answered["score"],
        "verdict": answered.get("verdict") or None,
        "feedback": answered.get("feedback", ""),
    }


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
