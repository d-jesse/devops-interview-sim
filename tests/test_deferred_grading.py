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
    # First pass: the bad one gets a single try, and the good one behind it is graded.
    assert _drain() == 1
    assert calls == ["poison", "fine"]
    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["grades"]["1"]["score"] == 8 and state["pending"] == [0] and state["failed"] == []

    for _ in range(MAX_PENDING_ATTEMPTS - 1):
        _drain()
    assert calls.count("poison") == MAX_PENDING_ATTEMPTS
    calls.clear()
    assert _drain() == 0 and calls == []

    # It is now reported as failed rather than as still waiting.
    state = user_client.get(f"/api/interview/{dealt['interview_id']}").json()
    assert state["pending"] == [] and state["failed"] == [0]
    user_client.post("/api/attempts", json={"interview_id": dealt["interview_id"]})
    assert user_client.get("/api/attempts").json()[0]["pending"] == 0


def test_a_grader_that_is_up_but_failing_costs_each_waiting_answer_one_try_per_pass(user_client, monkeypatch):
    dealt = _deal(user_client, length=3)
    grader_health.mark(False)
    for position in range(3):
        _answer(user_client, dealt["interview_id"], position)
    grader_health.mark(True)

    calls = []

    async def still_loading(question, answer):
        calls.append(answer)
        raise httpx.ReadTimeout("model still loading")

    monkeypatch.setattr("app.deferred.grade_answer", still_loading)
    assert _drain() == 0
    assert len(calls) == 3

    # The grader recovers before the tries run out, and everything is graded.
    monkeypatch.setattr("app.deferred.grade_answer", _grader(7))
    assert _drain() == 3


def test_a_full_line_or_an_unreachable_grader_does_not_use_up_tries(user_client, monkeypatch):
    from app.config import settings

    dealt = _deal(user_client, length=1)
    grader_health.mark(False)
    _answer(user_client, dealt["interview_id"], 0)
    grader_health.mark(True)

    monkeypatch.setattr("app.deferred.grade_answer", _grader(7))

    async def busy_passes():
        from app.grading_queue import grading_queue

        # A live answer holds the only slot and the line behind it is full.
        async with grading_queue.slot("someone-live"):
            monkeypatch.setattr(settings, "grading_max_waiting", 0)
            for _ in range(MAX_PENDING_ATTEMPTS + 2):
                assert await drain_pending() == 0
        monkeypatch.undo()

    asyncio.run(busy_passes())

    async def refused(question, answer):
        raise httpx.ConnectError("gone")

    monkeypatch.setattr("app.deferred.grade_answer", refused)
    for _ in range(MAX_PENDING_ATTEMPTS + 2):
        grader_health.mark(True)
        assert _drain() == 0

    grader_health.mark(True)
    monkeypatch.setattr("app.deferred.grade_answer", _grader(7))
    assert _drain() == 1


def test_a_position_is_never_both_graded_and_waiting(user_client, monkeypatch):
    from app.interviews import defer_grade, record_grade

    dealt = _deal(user_client, length=2)
    interview_id = dealt["interview_id"]
    result = asyncio.run(_grader(6)(None, None))

    # Graded first, deferred second: the deferral is dropped.
    record_grade(interview_id, 0, "a", result)
    defer_grade(interview_id, 0, "a again")
    # Deferred first, graded second: the grade clears the waiting copy.
    defer_grade(interview_id, 1, "b")
    record_grade(interview_id, 1, "b", result)

    state = user_client.get(f"/api/interview/{interview_id}").json()
    assert sorted(state["grades"]) == ["0", "1"] and state["pending"] == []
    monkeypatch.setattr("app.deferred.grade_answer", _grader(1))
    assert _drain() == 0


def test_a_grade_or_follow_up_that_lands_after_saving_reaches_history(user_client, monkeypatch):
    dealt = _deal(user_client, length=2)
    interview_id = dealt["interview_id"]

    async def grade(question, answer):
        return {**(await _grader(4)(question, answer)), "follow_up": "And then?"}

    async def grade_follow_up(question, first_result, answer):
        return await _grader(8)(question, answer)

    monkeypatch.setattr("app.main.grade_answer", grade)
    monkeypatch.setattr("app.main.grade_follow_up", grade_follow_up)
    _answer(user_client, interview_id, 0)
    user_client.post("/api/attempts", json={"interview_id": interview_id})
    assert len(user_client.get("/api/attempts").json()[0]["questions"]) == 1

    # The interview was saved early; later activity still shows up.
    _answer(user_client, interview_id, 1)
    user_client.post("/api/grade/follow-up", json={"interview_id": interview_id, "position": 0, "answer": "more"})
    attempt = user_client.get("/api/attempts").json()[0]
    assert [q["score"] for q in attempt["questions"]] == [4, 4]
    assert attempt["questions"][0]["follow_up"]["score"] == 8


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
