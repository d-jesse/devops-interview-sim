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


# ---------- review mode: retry the questions you missed ----------


def _take_interview(client, monkeypatch, score, length=4):
    dealt = _deal(client, length)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(score))
    for position in range(len(dealt["questions"])):
        _grade(client, dealt["interview_id"], position)
    client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    return dealt


def _deal_review(client, length=10):
    return client.post("/api/interview", json={"mode": "review", "length": length})


def test_review_requires_sign_in(client):
    assert _deal_review(client).status_code == 401
    assert client.get("/api/review").status_code == 401


def test_review_deals_only_questions_the_user_scored_low_on(user_client, monkeypatch):
    assert user_client.get("/api/review").json() == {"due": 0}
    assert _deal_review(user_client).status_code == 400

    dealt = _take_interview(user_client, monkeypatch, score=3)
    assert user_client.get("/api/review").json() == {"due": 4}

    review = _deal_review(user_client).json()
    assert {q["prompt"] for q in review["questions"]} == {q["prompt"] for q in dealt["questions"]}
    for q in review["questions"]:
        assert set(q.keys()) == {"prompt", "category"}


def test_a_question_leaves_the_review_list_once_it_is_answered_well(user_client, monkeypatch):
    _take_interview(user_client, monkeypatch, score=3)
    review = _deal_review(user_client, length=1).json()
    assert len(review["questions"]) == 1

    monkeypatch.setattr("app.main.grade_answer", _fake_grader(9))
    _grade(user_client, review["interview_id"], 0)
    user_client.post("/api/attempts", json={"interview_id": review["interview_id"]})

    assert user_client.get("/api/review").json() == {"due": 3}
    remaining = {q["prompt"] for q in _deal_review(user_client).json()["questions"]}
    assert review["questions"][0]["prompt"] not in remaining


def test_review_is_per_user(client, monkeypatch):
    client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    _take_interview(client, monkeypatch, score=2)
    client.post("/api/auth/logout")
    client.post(
        "/api/auth/register",
        json={"email": "carol@example.com", "password": "correct-horse-battery", "name": "Carol"},
    )
    assert client.get("/api/review").json() == {"due": 0}


def test_history_never_exposes_bank_question_ids(user_client, monkeypatch):
    _take_interview(user_client, monkeypatch, score=5)
    resp = user_client.get("/api/attempts")
    assert "question_id" not in resp.text
    for q in resp.json()[0]["questions"]:
        assert "question_id" not in q


def test_history_lists_newest_first_even_within_the_same_second(user_client, monkeypatch):
    for score in (2, 5, 9):
        _take_interview(user_client, monkeypatch, score=score, length=1)
    assert [a["avg_score"] for a in user_client.get("/api/attempts").json()] == [9, 5, 2]


# ---------- resuming an interview after a reload ----------


def test_snapshot_returns_dealt_questions_and_grades_without_bank_content(user_client, monkeypatch):
    dealt = _deal(user_client, length=3)
    monkeypatch.setattr("app.main.grade_answer", _fake_grader(7))
    _grade(user_client, dealt["interview_id"], 1)

    resp = user_client.get(f"/api/interview/{dealt['interview_id']}")
    assert resp.status_code == 200
    state = resp.json()
    assert state["questions"] == dealt["questions"]
    assert list(state["grades"]) == ["1"]
    assert state["grades"]["1"]["score"] == 7
    assert state["saved"] is False
    for leaked in ("rubric", "model_answer", "question_id", '"id"'):
        assert leaked not in resp.text

    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    assert user_client.get(f"/api/interview/{dealt['interview_id']}").json()["saved"] is True


def test_snapshot_of_another_users_interview_is_not_found(client):
    client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "password": "correct-horse-battery", "name": "Alice"},
    )
    dealt = _deal(client, length=1)
    client.post("/api/auth/logout")
    # Signed out, and then as someone else: the id alone is not enough.
    assert client.get(f"/api/interview/{dealt['interview_id']}").status_code == 404
    client.post(
        "/api/auth/register",
        json={"email": "carol@example.com", "password": "correct-horse-battery", "name": "Carol"},
    )
    assert client.get(f"/api/interview/{dealt['interview_id']}").status_code == 404
    assert client.get("/api/interview/no-such-id").status_code == 404


def test_anonymous_interview_can_be_resumed_by_whoever_holds_its_id(client):
    dealt = _deal(client, length=1)
    assert client.get(f"/api/interview/{dealt['interview_id']}").status_code == 200
