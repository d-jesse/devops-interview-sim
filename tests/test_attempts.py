"""History is built from the server's own record of an interview, never
from scores the browser reports."""

FIXTURE_CATEGORIES = ["linux-shell", "kubernetes"]


def _fake_grader(score):
    async def grade(question, answer):
        return {
            "score": score,
            "verdict": "Solid",
            "strengths": ["Named the right tool"],
            "gaps": ["No mention of flags"],
            "feedback": "Good start.",
            "meta": {"model": "fake-model", "duration_ms": 1},
        }

    return grade


def _deal(client, length=2):
    resp = client.post("/api/interview", json={"category_ids": FIXTURE_CATEGORIES, "length": length})
    return resp.json()


def _grade(client, interview_id, position, answer="Use lsof."):
    return client.post(
        "/api/grade", json={"interview_id": interview_id, "position": position, "answer": answer}
    )


def test_create_attempt_requires_auth(client):
    resp = client.post("/api/attempts", json={"interview_id": "anything"})
    assert resp.status_code == 401


def test_get_attempts_requires_auth(client):
    assert client.get("/api/attempts").status_code == 401


def test_saved_attempt_comes_from_the_server_record(user_client, monkeypatch):
    dealt = _deal(user_client)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(8))
    assert _grade(user_client, dealt["interview_id"], 0, "my first answer").status_code == 200
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(5))
    assert _grade(user_client, dealt["interview_id"], 1, "my second answer").status_code == 200

    saved = user_client.post(
        "/api/attempts", json={"interview_id": dealt["interview_id"], "grading_mode": "end"}
    )
    assert saved.status_code == 200

    attempts = user_client.get("/api/attempts").json()
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt["id"] == saved.json()["id"]
    assert attempt["avg_score"] == 6.5
    assert attempt["length"] == 2
    assert attempt["model"] == "fake-model"
    assert attempt["grading_mode"] == "end"
    assert [q["score"] for q in attempt["questions"]] == [8, 5]
    first = attempt["questions"][0]
    assert first["prompt"] == dealt["questions"][0]["prompt"]
    assert first["answer"] == "my first answer"
    assert first["feedback"] == "Good start."
    assert first["gaps"] == ["No mention of flags"]
    assert first["category_id"] in FIXTURE_CATEGORIES


def test_client_supplied_scores_are_ignored(user_client, monkeypatch):
    dealt = _deal(user_client, length=1)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(2))
    _grade(user_client, dealt["interview_id"], 0)

    forged = {
        "interview_id": dealt["interview_id"],
        "avg_score": 10,
        "questions": [{"category": "x", "prompt": "x", "score": 10}],
    }
    assert user_client.post("/api/attempts", json=forged).status_code == 200
    assert user_client.get("/api/attempts").json()[0]["avg_score"] == 2


def test_saving_twice_does_not_duplicate(user_client, monkeypatch):
    dealt = _deal(user_client, length=1)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(7))
    _grade(user_client, dealt["interview_id"], 0)

    body = {"interview_id": dealt["interview_id"]}
    first = user_client.post("/api/attempts", json=body).json()["id"]
    second = user_client.post("/api/attempts", json=body).json()["id"]
    assert first == second
    assert len(user_client.get("/api/attempts").json()) == 1


def test_nothing_to_save_before_any_answer_is_graded(user_client):
    dealt = _deal(user_client)
    resp = user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    assert resp.status_code == 400
    assert user_client.get("/api/attempts").json() == []


def test_unknown_interview_cannot_be_saved(user_client):
    assert user_client.post("/api/attempts", json={"interview_id": "nope"}).status_code == 404


def test_one_user_cannot_save_or_see_another_users_interview(client, monkeypatch):
    client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    dealt = _deal(client, length=1)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(9))
    _grade(client, dealt["interview_id"], 0)
    client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    client.post("/api/auth/logout")

    client.post(
        "/api/auth/register",
        json={"email": "carol@example.com", "password": "correct-horse-battery", "name": "Carol"},
    )
    assert client.post("/api/attempts", json={"interview_id": dealt["interview_id"]}).status_code == 404
    assert client.get("/api/attempts").json() == []


def test_interview_started_signed_out_can_be_saved_after_signing_in(client, monkeypatch):
    dealt = _deal(client, length=1)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(6))
    _grade(client, dealt["interview_id"], 0)

    client.post(
        "/api/auth/register",
        json={"email": "dave@example.com", "password": "correct-horse-battery", "name": "Dave"},
    )
    assert client.post("/api/attempts", json={"interview_id": dealt["interview_id"]}).status_code == 200
    assert client.get("/api/attempts").json()[0]["avg_score"] == 6


def test_stale_unsaved_interviews_are_purged(client):
    from app.db import get_connection
    from app.interviews import purge_stale

    dealt = _deal(client, length=1)
    fresh = _deal(client, length=1)
    conn = get_connection()
    conn.execute(
        "UPDATE interviews SET created_at = datetime('now', '-3 days') WHERE id = ?",
        (dealt["interview_id"],),
    )
    conn.commit()
    conn.close()

    purge_stale()

    conn = get_connection()
    remaining = [row["id"] for row in conn.execute("SELECT id FROM interviews")]
    conn.close()
    assert remaining == [fresh["interview_id"]]
