"""Usage figures for the admin page: who is using the site, how they are
scoring, and which questions and topics are hardest."""

import json
from collections import defaultdict

from app.db import get_connection
from app.grader_health import availability_history
from app.interviews import pending_counts

DAYS = 14


def usage_stats() -> dict:
    conn = get_connection()
    try:
        users_total = conn.execute("SELECT count(*) FROM users WHERE is_admin = 0").fetchone()[0]
        users_week = conn.execute(
            "SELECT count(*) FROM users WHERE is_admin = 0 AND created_at >= datetime('now', '-7 days')"
        ).fetchone()[0]
        started_48h = conn.execute("SELECT count(*) FROM interviews").fetchone()[0]
        saved_48h = conn.execute(
            "SELECT count(*) FROM interviews WHERE attempt_id IS NOT NULL"
        ).fetchone()[0]
        signups_by_day = dict(
            conn.execute(
                """SELECT date(created_at), count(*) FROM users
                   WHERE is_admin = 0 AND created_at >= datetime('now', ?) GROUP BY 1""",
                (f"-{DAYS} days",),
            ).fetchall()
        )
        attempts = conn.execute(
            """SELECT a.id, a.avg_score, a.length, a.created_at, a.questions_json, u.email
               FROM attempts a JOIN users u ON u.id = a.user_id
               ORDER BY a.created_at DESC, a.id DESC"""
        ).fetchall()
        latency = conn.execute(
            "SELECT avg(latency_ms) FROM grader_checks WHERE ok = 1 AND checked_at >= datetime('now', '-1 day')"
        ).fetchone()[0]
        days = [
            row[0]
            for row in conn.execute(
                f"""WITH RECURSIVE d(day, n) AS (
                        SELECT date('now'), 0 UNION ALL SELECT date(day, '-1 day'), n + 1 FROM d WHERE n < {DAYS - 1}
                    ) SELECT day FROM d ORDER BY day"""  # nosec B608 - DAYS is a module constant
            ).fetchall()
        ]
    finally:
        conn.close()

    interviews_by_day: dict[str, int] = defaultdict(int)
    topics: dict[str, list[int]] = defaultdict(list)
    questions: dict[str, dict] = {}
    scenarios: dict[str, list[float]] = defaultdict(list)
    answers = 0
    score_total = 0
    for row in attempts:
        interviews_by_day[row["created_at"][:10]] += 1
        saved = json.loads(row["questions_json"])
        if saved and saved[0].get("scenario") and row["avg_score"] is not None:
            scenarios[saved[0]["scenario"]].append(row["avg_score"])
        for q in saved:
            if not isinstance(q.get("score"), int):
                continue
            answers += 1
            score_total += q["score"]
            topics[q["category"]].append(q["score"])
            entry = questions.setdefault(q["prompt"], {"prompt": q["prompt"], "category": q["category"], "scores": []})
            entry["scores"].append(q["score"])

    def mean(values: list[float]) -> float:
        return round(sum(values) / len(values), 1)

    history = availability_history()
    return {
        "users": {"total": users_total, "last_7_days": users_week},
        "interviews": {
            "saved_total": len(attempts),
            "saved_last_7_days": sum(interviews_by_day[d] for d in days[-7:]),
            # Interviews are kept for 48 hours, saved or not, so this is
            # the only window in which "started" can be counted.
            "started_last_48_hours": started_48h,
            "saved_of_those": saved_48h,
        },
        "answers": {"graded_total": answers, "average_score": round(score_total / answers, 1) if answers else None},
        "by_day": [
            {"day": d, "interviews": interviews_by_day.get(d, 0), "signups": signups_by_day.get(d, 0)} for d in days
        ],
        "topics": sorted(
            ({"name": name, "average": mean(scores), "answers": len(scores)} for name, scores in topics.items()),
            key=lambda t: t["average"],
        ),
        # Needs at least two answers, so one bad answer does not put a
        # question at the top of the list.
        "hardest_questions": sorted(
            (
                {
                    "prompt": q["prompt"],
                    "category": q["category"],
                    "average": mean(q["scores"]),
                    "answers": len(q["scores"]),
                }
                for q in questions.values()
                if len(q["scores"]) >= 2
            ),
            key=lambda q: q["average"],
        )[:10],
        # One row per scenario that has been played and saved.
        "scenarios": sorted(
            ({"title": title, "plays": len(scores), "average": mean(scores)} for title, scores in scenarios.items()),
            key=lambda s: s["average"],
        ),
        "recent": [
            {"when": row["created_at"], "email": row["email"], "average": row["avg_score"], "length": row["length"]}
            for row in attempts[:15]
        ],
        "outage_backlog": dict(zip(("waiting", "abandoned"), pending_counts(), strict=True)),
        "grader": {
            "uptime_24h": history["uptime_24h"],
            "uptime_7d": history["uptime_7d"],
            "probe_latency_ms": round(latency) if latency is not None else None,
        },
    }
