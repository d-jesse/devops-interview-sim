"""When the grading model is unreachable, answers are kept and graded once
it is back, instead of the candidate being turned away."""

import asyncio

import httpx

from app.deferred import drain_pending
from app.grader_health import grader_health
from app.interviews import MAX_PENDING_ATTEMPTS

CATEGORIES = ["linux-shell", "kubernetes"]


def _grader(score, seen=None):
    async def grade(question, answer):
        if seen is not None:
            seen.append(answer)
        return {"score": score, "verdict": "Graded later", "strengths": [], "gaps": [], "feedback": "f",
                "follow_up": "", "meta": {"model": "fake-model", "duration_ms": 1}}

    return grade


def _deal(client, length=2):
    return client.post("/api/interview", json={"category_ids": CATEGORIES, "length": length}).json()


def _answer(client, interview_id, position, answer="my answer"):
    return client.post("/api/grade", json={"interview_id": interview_id, "position": position, "answer": answer})


def _drain():
    return asyncio.run(drain_pending())


def test_answer_given_during_an_outage_is_graded_when_the_grader_returns(user_client, monkeypatch):
    dealt = _deal(user_client)
    grader_health.mark(False)
    assert _answer(user_client, dealt["interview_id"], 0, "typed during the outage").status_code == 202

    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["pending"] == [0] and state["grades"] == {}

    # Still down: nothing happens, and nothing is lost.
    seen = []
    monkeypatch.setattr("app.deferred.grade_answer", _grader(7, seen))
    assert _drain() == 0 and seen == []

    grader_health.mark(True)
    assert _drain() == 1
    assert seen == ["typed during the outage"]
    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["pending"] == [] and state["grades"]["0"]["score"] == 7


def test_resubmitting_a_waiting_answer_does_not_replace_it(user_client, monkeypatch):
    dealt = _deal(user_client)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0, "first")
    grader_health.mark(True)

    async def must_not_run(question, answer):
        raise AssertionError("a waiting answer was graded live")

    monkeypatch.setattr("app.main.grade_answer", must_not_run)
    again = _answer(user_client, dealt["interview_id"], 0, "second")
    assert again.status_code == 202

    seen = []
    monkeypatch.setattr("app.deferred.grade_answer", _grader(5, seen))
    _drain()
    assert seen == ["first"]


def test_interview_saved_during_an_outage_fills_in_as_answers_are_graded(user_client, monkeypatch):
    dealt = _deal(user_client)
    monkeypatch.setattr("app.main.grade_answer", _grader(9))
    _answer(user_client, dealt["interview_id"], 0)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 1, "the late one")

    assert user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]}).status_code == 200
    attempt = user_client.get("/api/attempts").json()[0]
    assert attempt["avg_score"] == 9 and len(attempt["questions"]) == 1 and attempt["pending"] == 1

    grader_health.mark(True)
    monkeypatch.setattr("app.deferred.grade_answer", _grader(5))
    _drain()

    attempt = user_client.get("/api/attempts").json()[0]
    assert [q["score"] for q in attempt["questions"]] == [9, 5]
    assert attempt["avg_score"] == 7 and attempt["pending"] == 0
    assert attempt["questions"][1]["answer"] == "the late one"


def test_interview_with_only_waiting_answers_can_be_saved(user_client, monkeypatch):
    dealt = _deal(user_client, length=1)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0)
    assert user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]}).status_code == 200
    attempt = user_client.get("/api/attempts").json()[0]
    assert attempt["avg_score"] is None and attempt["questions"] == [] and attempt["pending"] == 1

    grader_health.mark(True)
    monkeypatch.setattr("app.deferred.grade_answer", _grader(6))
    _drain()
    assert user_client.get("/api/attempts").json()[0]["avg_score"] == 6


def test_grader_going_away_mid_drain_stops_and_keeps_the_rest(user_client, monkeypatch):
    dealt = _deal(user_client)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0)
    _answer(user_client, dealt["interview_id"], 1)
    grader_health.mark(True)

    async def refused(question, answer):
        raise httpx.ConnectError("gone again")

    monkeypatch.setattr("app.deferred.grade_answer", refused)
    assert _drain() == 0
    assert grader_health.up is False
    assert user_client.get(f"/api/interview/{dealt['interview_id']}").json()["pending"] == [0, 1]


def test_an_answer_the_grader_keeps_failing_on_is_given_up_on_and_does_not_block_others(user_client, monkeypatch):
    dealt = _deal(user_client)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0, "poison")
    _answer(user_client, dealt["interview_id"], 1, "fine")
    grader_health.mark(True)

    calls = []

    async def grade(question, answer):
        calls.append(answer)
        if answer == "poison":
            raise ValueError("model returned nonsense")
        return await _grader(8)(question, answer)

    monkeypatch.setattr("app.deferred.grade_answer", grade)
    assert _drain() == 1
    assert calls.count("poison") == MAX_PENDING_ATTEMPTS
    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["grades"]["1"]["score"] == 8
    # Left in place, untried from now on, until its interview is purged.
    assert state["pending"] == [0]
    calls.clear()
    assert _drain() == 0 and calls == []


def test_follow_up_is_not_deferred(user_client, monkeypatch):
    dealt = _deal(user_client, length=1)

    async def grade(question, answer):
        return {**(await _grader(5)(question, answer)), "follow_up": "And then?"}

    monkeypatch.setattr("app.main.grade_answer", grade)
    _answer(user_client, dealt["interview_id"], 0)
    grader_health.mark(False)
    resp = user_client.post(
        "/api/grade/follow-up", json={"interview_id": dealt["interview_id"], "position": 0, "answer": "x"}
    )
    assert resp.status_code == 503 and resp.json()["code"] == "grader_offline"
