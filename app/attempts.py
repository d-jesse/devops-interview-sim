import json

from app.db import get_connection

# After this many failed tries a waiting answer is given up on. Lives here
# rather than in interviews.py, which imports this module.
MAX_PENDING_TRIES = 5


def save_attempt(
    user_id: int,
    length: int,
    model: str,
    grading_mode: str,
    avg_score: float | None,
    questions: list[dict],
) -> int:
    conn = get_connection()
    try:
        cur = conn.execute(
            """INSERT INTO attempts (user_id, length, model, grading_mode, avg_score, questions_json)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, length, model, grading_mode, avg_score, json.dumps(questions)),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_attempt(attempt_id: int, model: str, avg_score: float | None, questions: list[dict]) -> None:
    """Replace a saved attempt's contents, when answers that were waiting
    for the grader are graded after the interview was saved."""
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE attempts SET model = ?, avg_score = ?, questions_json = ? WHERE id = ?",
            (model, avg_score, json.dumps(questions), attempt_id),
        )
        conn.commit()
    finally:
        conn.close()


def _public(question: dict) -> dict:
    """A saved question as the browser may see it: without the bank id."""
    return {k: v for k, v in question.items() if k != "question_id"}


def latest_scores(user_id: int) -> list[dict]:
    """The user's most recent score on each question they have been
    graded on, as {"question_id" or None, "prompt", "score"}. Interviews
    saved before ids were recorded carry only the prompt."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT questions_json FROM attempts WHERE user_id = ? ORDER BY created_at, id",
            (user_id,),
        ).fetchall()
    finally:
        conn.close()

    latest: dict[str, dict] = {}
    for row in rows:
        for q in json.loads(row["questions_json"]):
            if isinstance(q.get("score"), int):
                # Later attempts overwrite earlier ones for the same prompt.
                latest[q["prompt"]] = {
                    "question_id": q.get("question_id"),
                    "prompt": q["prompt"],
                    "score": q["score"],
                }
    return list(latest.values())


def list_attempts(user_id: int) -> list[dict]:
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT id, length, model, grading_mode, avg_score, questions_json, created_at
               FROM attempts WHERE user_id = ? ORDER BY created_at DESC, id DESC""",
            (user_id,),
        ).fetchall()
        # Answers of a saved interview that are still waiting for the grader.
        waiting = dict(
            conn.execute(
                """SELECT i.attempt_id, count(*) FROM pending_grades p
                   JOIN interviews i ON i.id = p.interview_id
                   WHERE i.user_id = ? AND i.attempt_id IS NOT NULL AND p.attempts < ?
                   GROUP BY i.attempt_id""",
                (user_id, MAX_PENDING_TRIES),
            ).fetchall()
        )
    finally:
        conn.close()

    out = []
    for row in rows:
        out.append(
            {
                "id": row["id"],
                "length": row["length"],
                "model": row["model"],
                "grading_mode": row["grading_mode"],
                "avg_score": row["avg_score"],
                "questions": [_public(q) for q in json.loads(row["questions_json"])],
                "created_at": row["created_at"],
                "pending": waiting.get(row["id"], 0),
            }
        )
    return out
