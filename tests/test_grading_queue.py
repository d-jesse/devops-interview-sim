import asyncio

import httpx

from app.config import settings
from app.grader_health import grader_health
from app.grading_queue import GradingQueue, QueueFull


async def _fake_grade_answer(question, answer):
    return {"score": 8, "verdict": "Strong answer", "strengths": [], "gaps": [], "feedback": "",
            "meta": {"model": "fake-model", "duration_ms": 1}}


def test_queue_grades_in_arrival_order_and_reports_position():
    async def scenario():
        queue = GradingQueue()
        release = asyncio.Event()
        order = []

        async def job(ticket):
            async with queue.slot(ticket):
                order.append(ticket)
                await release.wait()

        tasks = []
        for ticket in ("a", "b", "c"):
            tasks.append(asyncio.create_task(job(ticket)))
            await asyncio.sleep(0)

        # "a" holds the single slot; the other two wait in line behind it.
        assert queue.in_flight == 1
        assert queue.waiting == 2
        assert queue.position("a") == 0
        assert queue.position("b") == 1
        assert queue.position("c") == 2
        assert queue.position("never-seen") == 0

        release.set()
        await asyncio.gather(*tasks)
        assert order == ["a", "b", "c"]
        assert queue.in_flight == 0
        assert queue.waiting == 0

    asyncio.run(scenario())


def test_queue_turns_away_requests_past_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "grading_max_waiting", 1)

    async def scenario():
        queue = GradingQueue()
        release = asyncio.Event()

        async def job(ticket):
            async with queue.slot(ticket):
                await release.wait()

        running = asyncio.create_task(job("running"))
        await asyncio.sleep(0)
        waiting = asyncio.create_task(job("waiting"))
        await asyncio.sleep(0)

        try:
            async with queue.slot("one-too-many"):
                raise AssertionError("should not have been admitted")
        except QueueFull:
            pass
        # Being turned away must not leave a ghost entry in the line.
        assert queue.waiting == 1

        release.set()
        await asyncio.gather(running, waiting)

    asyncio.run(scenario())


def test_cancelled_waiter_leaves_the_line():
    async def scenario():
        queue = GradingQueue()
        release = asyncio.Event()

        async def job(ticket):
            async with queue.slot(ticket):
                await release.wait()

        running = asyncio.create_task(job("running"))
        await asyncio.sleep(0)
        waiter = asyncio.create_task(job("gave-up"))
        await asyncio.sleep(0)
        assert queue.waiting == 1

        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        assert queue.waiting == 0

        release.set()
        await running

    asyncio.run(scenario())


# ---------- /api/grade behaviour around the queue ----------


def test_grade_refuses_immediately_when_grader_is_offline(client, monkeypatch, interview_id):
    called = False

    async def should_not_run(question, answer):
        nonlocal called
        called = True

    monkeypatch.setattr("app.main.grade_answer", should_not_run)
    grader_health.mark(False)

    resp = client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof."})
    assert resp.status_code == 503
    assert resp.json()["code"] == "grader_offline"
    assert resp.headers["retry-after"] == "60"
    assert called is False


def test_grade_reports_offline_and_remembers_it_when_connection_fails(client, monkeypatch, interview_id):
    async def connection_refused(question, answer):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("app.main.grade_answer", connection_refused)
    resp = client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof."})
    assert resp.status_code == 503
    assert resp.json()["code"] == "grader_offline"
    assert "connection refused" not in resp.text
    assert grader_health.up is False


def test_grade_reports_busy_when_the_line_is_full(client, monkeypatch, interview_id):
    monkeypatch.setattr("app.main.grade_answer", _fake_grade_answer)
    monkeypatch.setattr(settings, "grading_max_waiting", 0)
    resp = client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof."})
    assert resp.status_code == 503
    assert resp.json()["code"] == "grader_busy"
    assert resp.headers["retry-after"] == "20"


def test_grade_accepts_a_ticket_and_rejects_an_oversized_one(client, monkeypatch, interview_id):
    monkeypatch.setattr("app.main.grade_answer", _fake_grade_answer)
    ok = client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof.", "ticket": "abc-123"})
    assert ok.status_code == 200
    too_long = client.post("/api/grade", json={"interview_id": interview_id, "position": 0, "answer": "Use lsof.", "ticket": "x" * 65})
    assert too_long.status_code == 422


def test_queue_position_endpoint_for_unknown_ticket(client):
    resp = client.get("/api/grade/queue", params={"ticket": "nobody"})
    assert resp.status_code == 200
    assert resp.json() == {"position": 0, "waiting": 0}
