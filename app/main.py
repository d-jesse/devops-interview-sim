import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import mailer
from app.admin_stats import usage_stats
from app.attempts import latest_scores, list_attempts
from app.auth import (
    check_login,
    create_session,
    current_user,
    destroy_session,
    hash_password,
    require_admin,
    require_user,
    session_key,
)
from app.config import settings
from app.db import init_db
from app.deferred import deferred_grading_loop
from app.grader_health import availability_history, grader_health, monitor_loop
from app.grading import grade_answer, grade_follow_up
from app.grading_queue import QueueFull, grading_queue
from app.interviews import (
    InterviewError,
    create_interview,
    debrief,
    defer_grade,
    is_pending,
    next_part,
    pending_counts,
    question_at,
    record_follow_up,
    record_grade,
    recorded_grade,
    save_to_history,
    snapshot,
)
from app.metrics import (
    FAILED_ANSWERS,
    GRADING_DURATION,
    GRADING_REQUESTS,
    INTERVIEWS_STARTED,
    PENDING_ANSWERS,
    MetricsMiddleware,
)
from app.password_reset import TOKEN_MINUTES as RESET_TOKEN_MINUTES
from app.password_reset import consume_token as consume_reset_token
from app.password_reset import create_token as create_reset_token
from app.question_bank import find_question, full_bank, public_categories, review_questions, sample_questions
from app.scenarios import available as scenarios_available
from app.scenarios import by_title as scenario_by_title
from app.scenarios import cheatsheet_category, overview, pick_scenario, public_stage, stage_ids
from app.security_headers import API_CSP, BASE_HEADERS, HSTS, content_security_policy, hashes_for
from app.users import (
    create_user,
    delete_user,
    get_user_by_email,
    get_user_by_google_sub,
    get_user_by_id,
    link_google_account,
    seed_admin,
    set_password,
)
from app.version import VERSION

logger = logging.getLogger("devops-interview-sim")

# Keyed by request.client.host, which is only the real visitor IP because
# uvicorn is run with --proxy-headers --forwarded-allow-ips=127.0.0.1 and
# Caddy (the only thing that can reach uvicorn at all) sets X-Forwarded-For
# correctly. Without that, every request would look like it came from
# Caddy itself and this limit would apply globally across all visitors
# combined rather than per visitor.
limiter = Limiter(key_func=get_remote_address)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_admin()
    background = []
    # Both background jobs talk to the grading machine, and both are off
    # when the probe interval is 0 (the test suite does this).
    if settings.grader_probe_interval_seconds > 0:
        background = [asyncio.create_task(monitor_loop()), asyncio.create_task(deferred_grading_loop())]
    yield
    for task in background:
        task.cancel()


# Auto-generated API docs are off: /openapi.json would publicly list every
# route, including the admin ones.
app = FastAPI(
    title="devops-interview-sim", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
)
app.state.limiter = limiter
app.add_middleware(MetricsMiddleware)
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
# Pages that must never be served by the public StaticFiles mount.
PRIVATE_DIR = Path(__file__).resolve().parent.parent / "private"

# One policy for every public page. The admin page gets its own, so its
# script hash is never sent to visitors who cannot see the page.
PUBLIC_CSP = content_security_policy(
    hashes_for(*sorted(STATIC_DIR.glob("*.html")), PRIVATE_DIR / "404.html")
)
ADMIN_CSP = content_security_policy(hashes_for(PRIVATE_DIR / "admin.html"))


@app.exception_handler(StarletteHTTPException)
async def not_found_page(request: Request, exc: StarletteHTTPException):
    """A readable page for a person who followed a bad link. Every 404
    for a page address comes through here, whether the path is unknown
    or is an admin page the visitor may not see, so the two stay
    indistinguishable. API paths keep the plain JSON error."""
    if exc.status_code == 404 and not request.url.path.startswith("/api/"):
        return FileResponse(PRIVATE_DIR / "404.html", status_code=404)
    return await http_exception_handler(request, exc)


CACHEABLE_SUFFIXES = (".svg", ".png", ".jpg", ".ico", ".webp")


@app.middleware("http")
async def response_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in BASE_HEADERS.items():
        response.headers.setdefault(name, value)
    # Only where the site is served over HTTPS; on plain-http local dev
    # this header would be ignored anyway.
    if settings.session_cookie_secure:
        response.headers.setdefault("Strict-Transport-Security", HSTS)
    if response.status_code == 304:
        # "Not modified" has no body and no content type. Browsers that
        # merge its headers into the cached page (Firefox does) must not
        # be handed the API policy, which would block the page's scripts.
        response.headers["Cache-Control"] = "no-cache"
    elif response.headers.get("content-type", "").startswith("text/html"):
        # Without this, browsers guess how long to keep a page and can
        # show a stale copy for hours after a deploy. no-cache still
        # allows a cheap 304 via the ETag; it just forces the check.
        response.headers["Cache-Control"] = "no-cache"
        response.headers.setdefault("Content-Security-Policy", PUBLIC_CSP)
    else:
        response.headers.setdefault("Content-Security-Policy", API_CSP)
        # Images and icons change rarely and are not sensitive, so let
        # browsers keep them for a day instead of asking every time.
        if request.url.path.endswith(CACHEABLE_SUFFIXES) and response.status_code == 200:
            response.headers.setdefault("Cache-Control", "public, max-age=86400")
    return response

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_STATE_COOKIE = "dis_oauth_state"
OAUTH_NEXT_COOKIE = "dis_oauth_next"


@app.get("/api/healthz")
async def healthz() -> dict:
    return {"status": "ok", "version": VERSION}


@app.get("/api/healthz/grading")
async def healthz_grading() -> JSONResponse:
    """Separate from /api/healthz on purpose: this one depends on the Mac
    Studio over Tailscale, so it can go down independently of the app
    itself. Point a second uptime check at this to tell the two apart."""
    up, _ = await grader_health.probe()
    if up:
        return JSONResponse({"status": "ok"})
    return JSONResponse({"status": "unreachable"}, status_code=503)


@app.get("/api/status")
async def status() -> dict:
    """Everything the public status page shows. The background monitor
    keeps the cached grader state fresh, so visitors loading this never
    trigger a probe of their own unless the monitor is disabled."""
    up = await grader_health.is_up(max_age=settings.grader_probe_interval_seconds + 30)
    return {
        "app": "ok",
        "grader": {
            "state": "online" if up else "offline",
            "waiting": grading_queue.waiting,
            "in_flight": grading_queue.in_flight,
        },
        "history": availability_history(),
    }


@app.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """Prometheus scrape endpoint. Not public: served only to a scraper on
    the same host, or one presenting METRICS_TOKEN. Everyone else gets
    the same 404 as a path that does not exist. Requests arriving through
    Caddy carry the visitor's address, not loopback, so the site's own
    visitors can never match the first rule."""
    client_host = request.client.host if request.client else ""
    token = settings.metrics_token
    presented = request.headers.get("authorization", "")
    authorized = client_host in ("127.0.0.1", "::1") or (
        bool(token) and secrets.compare_digest(presented, f"Bearer {token}")
    )
    if not authorized:
        raise HTTPException(status_code=404, detail="Not Found")
    # Read at scrape time: these change in the background worker and on
    # purge, so a gauge updated at each write would be easy to get wrong.
    waiting, abandoned = pending_counts()
    PENDING_ANSWERS.set(waiting)
    FAILED_ANSWERS.set(abandoned)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/categories")
async def categories() -> list[dict]:
    return public_categories()


class InterviewRequest(BaseModel):
    category_ids: list[str] = Field(default_factory=list, max_length=100)
    length: int
    # "review" deals the signed-in user's own missed questions instead of
    # a random set, and ignores category_ids.
    # "scenario" deals one unfolding situation and ignores both.
    mode: Literal["random", "review", "scenario"] = "random"
    # Titles of scenarios this browser has already been through, so the
    # next one is new where possible.
    seen: list[str] = Field(default_factory=list, max_length=100)
    # A scenario to go through again, by title. Only one the signed-in
    # user has already played: asking by title must not be a way to
    # find out which scenarios exist.
    replay: str = Field(default="", max_length=200)


@app.get("/api/scenarios")
async def scenarios_offered() -> dict:
    return {"available": scenarios_available()}


def _start_scenario(user: dict | None, seen: list[str], replay: str = "") -> dict:
    played: list[str] = []
    if user:
        # Their history says what they have done on other devices too.
        saved = reversed(list_attempts(user["id"]))
        played = [q["scenario"] for a in saved for q in a["questions"][:1] if "scenario" in q]
        seen = played + seen
    if replay:
        scenario = scenario_by_title(replay) if replay in played else None
        if scenario is None:
            raise HTTPException(status_code=404, detail="That scenario is not in your history")
    else:
        scenario = pick_scenario(seen)
    if scenario is None:
        raise HTTPException(status_code=404, detail="Scenario interviews are not available")
    ids = stage_ids(scenario)
    interview_id = create_interview(user["id"] if user else None, ids)
    # Only the first part. Each later one is handed over when the part
    # before it has been answered.
    return {
        "interview_id": interview_id,
        "questions": [public_stage(find_question(ids[0]))],
        "total": len(ids),
        "scenario": overview(ids[0]),
    }


@app.post("/api/interview")
@limiter.limit("10/minute")
async def start_interview(request: Request, req: InterviewRequest) -> dict:
    if req.length < 1:
        raise HTTPException(status_code=400, detail="Pick at least one question")
    user = current_user(request)
    if req.mode == "scenario":
        started = _start_scenario(user, req.seen, req.replay)
        INTERVIEWS_STARTED.labels("scenario").inc()
        return started
    if req.mode == "review":
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in to review your missed questions")
        questions = review_questions(latest_scores(user["id"]), req.length)
        if not questions:
            raise HTTPException(status_code=400, detail="Nothing to review: no saved answers scored low")
    else:
        questions = sample_questions(set(req.category_ids), req.length)
        if not questions:
            raise HTTPException(status_code=400, detail="No questions in the selected topics")
    interview_id = create_interview(user["id"] if user else None, [q["id"] for q in questions])
    INTERVIEWS_STARTED.labels("review" if req.mode == "review" else "questions").inc()
    # Bank ids stay on the server. The browser answers "question N of my
    # interview", which says nothing about the bank behind it.
    return {
        "interview_id": interview_id,
        "questions": [{"prompt": q["prompt"], "category": q["category"]} for q in questions],
    }


@app.get("/api/interview/{interview_id}")
@limiter.limit("30/minute")
async def resume_interview(request: Request, interview_id: str) -> dict:
    """The state of an interview in progress, so a reload or a closed tab
    does not throw away the answers already given."""
    user = current_user(request)
    try:
        state = snapshot(interview_id, user["id"] if user else None)
    except InterviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    state["grades"] = {position: _public_grade(result) for position, result in state["grades"].items()}
    return state


# Generous for a spoken-style answer, small enough that nobody can use
# the grader to process a book.
MAX_ANSWER_CHARS = 6000


class GradeRequest(BaseModel):
    interview_id: str = Field(max_length=64)
    # Zero-based position of the question within that interview.
    position: int
    answer: str = Field(default="", max_length=MAX_ANSWER_CHARS)
    # "I don't know this one." Scored 1 on the spot, without spending the
    # grading model's time on an empty answer.
    skipped: bool = False
    # Chosen by the browser so it can ask for its place in line while the
    # grade request itself is still open.
    ticket: str | None = Field(default=None, max_length=64)


SKIPPED_RESULT = {
    "score": 1,
    "verdict": "Skipped",
    "strengths": [],
    "gaps": ["No answer was given."],
    "feedback": "You skipped this one. It is on your review list, so you can come back to it.",
    "meta": {"model": None, "duration_ms": 0},
}


def _grader_unavailable(code: str, detail: str, retry_after: int) -> JSONResponse:
    return JSONResponse(
        {"detail": detail, "code": code},
        status_code=503,
        headers={"Retry-After": str(retry_after)},
    )


def _grader_busy() -> JSONResponse:
    GRADING_REQUESTS.labels("busy").inc()
    return _grader_unavailable(
        "grader_busy",
        "The grading model has a long line right now. Try again in a moment.",
        20,
    )


def _grader_offline() -> JSONResponse:
    GRADING_REQUESTS.labels("offline").inc()
    return _grader_unavailable(
        "grader_offline",
        "The grading model is offline right now. Your answer is still here, so try again in a few minutes.",
        60,
    )


@app.get("/api/grade/queue")
async def grade_queue(ticket: str = "") -> dict:
    return {"position": grading_queue.position(ticket), "waiting": grading_queue.waiting}


@app.post("/api/grade")
@limiter.limit("20/minute")
async def grade(request: Request, req: GradeRequest):
    try:
        question = question_at(req.interview_id, req.position, _user_id(request))
    except InterviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not req.skipped and not req.answer.strip():
        raise HTTPException(status_code=400, detail="Answer is empty")

    # Already graded: hand back the recorded result instead of letting the
    # same question be re-rolled for a better score.
    already = recorded_grade(req.interview_id, req.position)
    if already is not None:
        return _with_next_part(_public_grade(already), req)
    if is_pending(req.interview_id, req.position):
        return _deferred(req)

    if req.skipped:
        GRADING_REQUESTS.labels("skipped").inc()
        skipped = dict(SKIPPED_RESULT)
        if question.get("scenario"):
            skipped["feedback"] = "You skipped this part. The scenario carries on without it."
        return _with_next_part(_record(req.interview_id, req.position, "", skipped), req)

    result, refusal = await _run_grader(lambda: grade_answer(question, req.answer), question["id"], req.ticket)
    if refusal == "offline":
        # Keep the answer and grade it when the model is back, rather
        # than making the candidate come back and type it again.
        try:
            defer_grade(req.interview_id, req.position, req.answer)
        except InterviewError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        GRADING_REQUESTS.labels("deferred").inc()
        return _deferred(req)
    if refusal == "busy":
        return _grader_busy()
    if question.get("scenario"):
        # The next part of the scenario is the follow-up.
        result["follow_up"] = ""
    return _with_next_part(_record(req.interview_id, req.position, req.answer, result), req)


def _with_next_part(body: dict, req: GradeRequest) -> dict:
    """In a scenario interview, answering a part is what reveals the next
    one, so it travels with the response to the answer."""
    try:
        upcoming = next_part(req.interview_id, req.position)
        ending = None if upcoming else debrief(req.interview_id, req.position)
    except InterviewError:
        return body
    if upcoming:
        return {**body, "next": upcoming}
    # After the last part there is nothing left to give away, so the
    # candidate is told how the story ended.
    return {**body, "debrief": ending} if ending else body


def _deferred(req: GradeRequest) -> JSONResponse:
    body = {
        "deferred": True,
        "detail": "The grading model is offline right now. Your answer is saved and will be graded "
        "automatically when it is back.",
    }
    return JSONResponse(_with_next_part(body, req), status_code=202)


def _user_id(request: Request) -> int | None:
    user = current_user(request)
    return user["id"] if user else None


def _record(interview_id: str, position: int, answer: str, result: dict) -> dict:
    """Store a grade and return what is now on record. If two requests
    for the same question raced, both get the one that was stored, so
    the page never shows a score that history will not."""
    try:
        record_grade(interview_id, position, answer, result)
        return _public_grade(recorded_grade(interview_id, position))
    except InterviewError as exc:
        # The interview was deleted while the grader was working.
        raise HTTPException(status_code=404, detail=str(exc)) from exc


async def _run_grader(call, question_id: str, ticket: str | None):
    """One grading call, through the health check and the line. Returns
    (result, None), or (None, "offline") / (None, "busy") when the grader
    cannot take it. A grader that answers with something unusable raises
    the 502."""
    # Fail in milliseconds when the backend is known to be down, rather
    # than queueing an answer behind a connection that will time out.
    if not await grader_health.is_up():
        return None, "offline"

    try:
        async with grading_queue.slot(ticket or secrets.token_urlsafe(8)):
            start = time.monotonic()
            result = await call()
            GRADING_DURATION.observe(time.monotonic() - start)
    except QueueFull:
        return None, "busy"
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        logger.error("Grading backend unreachable for question_id=%s: %s", question_id, exc)
        grader_health.mark(False)
        return None, "offline"
    except Exception as exc:
        logger.error("Grading failed for question_id=%s: %s", question_id, exc)
        GRADING_REQUESTS.labels("error").inc()
        raise HTTPException(
            status_code=502,
            detail="The grading model is temporarily unavailable. Please try again in a moment.",
        ) from exc

    grader_health.mark(True)
    GRADING_REQUESTS.labels("ok").inc()
    return result, None


def _public_grade(stored: dict) -> dict:
    """A recorded grade as the browser first saw it, without the
    follow-up exchange that may have been attached since."""
    return {k: v for k, v in stored.items() if k != "follow_up_result"}


class FollowUpRequest(BaseModel):
    interview_id: str = Field(max_length=64)
    position: int
    answer: str = Field(max_length=MAX_ANSWER_CHARS)
    ticket: str | None = Field(default=None, max_length=64)


@app.post("/api/grade/follow-up")
@limiter.limit("20/minute")
async def grade_follow_up_answer(request: Request, req: FollowUpRequest):
    """Grade the answer to the follow-up question that came back with a
    grade. The follow-up is shown next to the question in history; it
    does not change the question's score."""
    try:
        question = question_at(req.interview_id, req.position, _user_id(request))
    except InterviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    first = recorded_grade(req.interview_id, req.position)
    if first is None or not first.get("follow_up"):
        raise HTTPException(status_code=404, detail="There is no follow-up question to answer here")
    if not req.answer.strip():
        raise HTTPException(status_code=400, detail="Answer is empty")
    if "follow_up_result" in first:
        return _public_follow_up(first["follow_up_result"])

    result, refusal = await _run_grader(
        lambda: grade_follow_up(question, first, req.answer), question["id"], req.ticket
    )
    # A follow-up is optional and part of the live conversation, so it is
    # not kept for later: it is simply unavailable while the grader is.
    if refusal == "offline":
        return _grader_offline()
    if refusal == "busy":
        return _grader_busy()
    try:
        return _public_follow_up(record_follow_up(req.interview_id, req.position, req.answer, result))
    except InterviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _public_follow_up(stored: dict) -> dict:
    return {k: stored.get(k) for k in ("score", "verdict", "strengths", "gaps", "feedback", "meta")}


# ---------- auth ----------


def _user_public(user: dict) -> dict:
    # Extra nav links come from the server so the static pages every
    # visitor downloads never mention admin-only pages at all.
    links = [{"label": "Cheatsheet", "href": "/admin"}] if user["is_admin"] else []
    return {
        "email": user["email"],
        "name": user["name"],
        "is_admin": bool(user["is_admin"]),
        "links": links,
        # Lets the account page offer "change password" only where there
        # is one (an account created through Google has none).
        "has_password": bool(user.get("has_password", user.get("password_hash"))),
    }


def _set_session_cookie(response, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        max_age=settings.session_ttl_days * 86400,
        path="/",
    )


@app.get("/api/auth/config")
async def auth_config() -> dict:
    return {
        "google_enabled": bool(settings.google_client_id and settings.google_client_secret),
        "reset_enabled": mailer.enabled(),
    }


@app.get("/api/auth/me")
async def auth_me(request: Request) -> dict:
    user = current_user(request)
    return {"user": _user_public(user) if user else None}


def _validate_new_password(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    # bcrypt reads only the first 72 bytes. Refuse longer passwords
    # rather than silently ignoring the rest.
    if len(password.encode()) > 72:
        raise HTTPException(status_code=400, detail="Password must be at most 72 characters")


class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)
    name: str = Field(max_length=200)


@app.post("/api/auth/register")
@limiter.limit("10/minute")
async def register(request: Request, req: RegisterRequest) -> JSONResponse:
    email = req.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Enter a valid email")
    _validate_new_password(req.password)
    if get_user_by_email(email):
        raise HTTPException(status_code=409, detail="An account with that email already exists")

    name = req.name.strip()[:80] or email
    user = create_user(email, name, password_hash=hash_password(req.password))
    token = create_session(user["id"])
    out = JSONResponse({"user": _user_public(user)})
    _set_session_cookie(out, token)
    return out


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)


@app.post("/api/auth/login")
@limiter.limit("5/minute")
async def login(request: Request, req: LoginRequest) -> JSONResponse:
    user = get_user_by_email(req.email.strip().lower())
    if not check_login(req.password, user["password_hash"] if user else None):
        raise HTTPException(status_code=401, detail="Wrong email or password")

    token = create_session(user["id"])
    out = JSONResponse({"user": _user_public(user)})
    _set_session_cookie(out, token)
    return out


@app.post("/api/auth/logout")
async def logout(request: Request) -> Response:
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        destroy_session(token)
    out = Response(status_code=204)
    out.delete_cookie(settings.session_cookie_name, path="/")
    return out


class ForgotPasswordRequest(BaseModel):
    email: str = Field(max_length=254)


RESET_SENT = {"detail": "If that address has an account, a reset link is on its way. It works for 30 minutes."}

# Emails being sent, kept so the tasks are not garbage-collected mid-flight.
_outgoing_mail: set[asyncio.Task] = set()


def _send_later(to: str, subject: str, body: str) -> None:
    task = asyncio.create_task(asyncio.to_thread(mailer.send, to, subject, body))
    _outgoing_mail.add(task)
    task.add_done_callback(_outgoing_mail.discard)


@app.post("/api/auth/forgot")
@limiter.limit("5/hour")
async def forgot_password(request: Request, req: ForgotPasswordRequest) -> dict:
    """Email a reset link. The answer is the same whether or not the
    address has an account, and the email goes out after the response,
    so neither the wording nor the timing says which addresses exist."""
    if not mailer.enabled():
        raise HTTPException(status_code=404, detail="Not found")
    user = get_user_by_email(req.email.strip().lower())
    # The admin password lives in the server's configuration, not here.
    if user and not user["is_admin"]:
        if user["password_hash"]:
            link = f"{settings.site_url.rstrip('/')}/reset?token={create_reset_token(user['id'])}"
            body = (
                "Someone asked to reset the password for this address on DevOps Interview Sim.\n\n"
                f"To choose a new password, open this link within {RESET_TOKEN_MINUTES} minutes:\n{link}\n\n"
                "If that was not you, ignore this email. Your password has not changed.\n"
            )
        else:
            body = (
                "Someone asked to reset the password for this address on DevOps Interview Sim.\n\n"
                "This account has no password: it signs in with Google. Use \"Continue with Google\" at "
                f"{settings.site_url.rstrip('/')}/signin\n\nIf that was not you, ignore this email.\n"
            )
        _send_later(user["email"], "Reset your DevOps Interview Sim password", body)
    return RESET_SENT


class ResetPasswordRequest(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=1024)


@app.post("/api/auth/reset")
@limiter.limit("10/hour")
async def reset_password(request: Request, req: ResetPasswordRequest) -> dict:
    # Checked before the token is spent, so a too-short password does not burn the link.
    _validate_new_password(req.password)
    user_id = consume_reset_token(req.token)
    user = get_user_by_id(user_id) if user_id else None
    if not user or user["is_admin"] or not user["password_hash"]:
        raise HTTPException(status_code=400, detail="That reset link is no longer valid. Ask for a new one.")
    # Signs out every session: whoever knew the old password is locked out.
    set_password(user["id"], hash_password(req.password))
    return {"detail": "Password changed. You can sign in now."}


def _safe_next_path(next_path: str | None) -> str:
    # "//host" and "/" + backslash + "host" are read by browsers as another
    # site, and browsers drop tabs and newlines before parsing, so
    # "/<tab>/host" is the same thing in disguise.
    if (
        next_path
        and next_path.startswith("/")
        and not next_path.startswith(("//", "/\\"))
        and not any(ord(ch) < 0x20 or ch == "\x7f" for ch in next_path)
    ):
        return next_path
    return "/app"


@app.get("/api/auth/google/login")
async def google_login(next: str | None = None) -> RedirectResponse:
    if not (settings.google_client_id and settings.google_client_secret):
        raise HTTPException(status_code=501, detail="Google sign-in is not configured on this server")

    state = secrets.token_urlsafe(24)
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    url = f"{GOOGLE_AUTHORIZE_URL}?{httpx.QueryParams(params)}"
    out = RedirectResponse(url)
    out.set_cookie(
        OAUTH_STATE_COOKIE, state, httponly=True, samesite="lax",
        secure=settings.session_cookie_secure, max_age=600, path="/",
    )
    out.set_cookie(
        OAUTH_NEXT_COOKIE, _safe_next_path(next), httponly=True, samesite="lax",
        secure=settings.session_cookie_secure, max_age=600, path="/",
    )
    return out


@app.get("/api/auth/google/callback")
async def google_callback(request: Request, code: str | None = None, state: str | None = None):
    expected_state = request.cookies.get(OAUTH_STATE_COOKIE)
    if not code or not state or not expected_state or state != expected_state:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")

    async with httpx.AsyncClient(timeout=15) as client:
        token_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        token_resp.raise_for_status()
        access_token = token_resp.json()["access_token"]

        userinfo_resp = await client.get(
            GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
        )
        userinfo_resp.raise_for_status()
        info = userinfo_resp.json()

    google_sub = info["sub"]
    # An address Google has not verified proves nothing about who owns
    # it, so it is never used to find or create an account.
    email = info.get("email", "").lower() if info.get("email_verified") is True else ""
    name = (info.get("name") or email or "Google user")[:80]

    user = get_user_by_google_sub(google_sub)
    if not user and email:
        existing = get_user_by_email(email)
        if existing and existing["is_admin"]:
            # The admin account signs in with its password only.
            raise HTTPException(status_code=403, detail="This account cannot use Google sign-in")
        if existing:
            link_google_account(existing["id"], google_sub)
            user = existing
    if not user:
        user = create_user(email or f"{google_sub}@google", name, google_sub=google_sub)

    token = create_session(user["id"])
    next_path = _safe_next_path(request.cookies.get(OAUTH_NEXT_COOKIE))
    out = RedirectResponse(next_path)
    _set_session_cookie(out, token)
    out.delete_cookie(OAUTH_STATE_COOKIE, path="/")
    out.delete_cookie(OAUTH_NEXT_COOKIE, path="/")
    return out


# ---------- history ----------


class SaveAttemptRequest(BaseModel):
    interview_id: str = Field(max_length=64)
    grading_mode: Literal["live", "end"] = "live"


@app.post("/api/attempts")
async def create_attempt(req: SaveAttemptRequest, user: dict = Depends(require_user)) -> dict:
    # The browser says which interview to save, not what the scores were:
    # those come from the server's own record of what the grader returned.
    try:
        attempt_id = save_to_history(req.interview_id, user["id"], req.grading_mode)
    except InterviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": attempt_id}


@app.get("/api/attempts")
async def get_attempts(user: dict = Depends(require_user)) -> list[dict]:
    return list_attempts(user["id"])


@app.get("/api/review")
async def review_summary(user: dict = Depends(require_user)) -> dict:
    """How many of the user's own questions are due another try. Their
    count, not the bank's."""
    return {"due": len(review_questions(latest_scores(user["id"])))}


# ---------- your own data ----------


@app.get("/api/account/export")
async def export_account(user: dict = Depends(require_user)) -> JSONResponse:
    """Everything stored about the signed-in user, as a file."""
    record = get_user_by_id(user["id"])
    body = {
        "account": {
            "email": record["email"],
            "name": record["name"],
            "created_at": record["created_at"],
            "signs_in_with_google": record["google_sub"] is not None,
        },
        "interviews": list_attempts(user["id"]),
    }
    return JSONResponse(
        body, headers={"Content-Disposition": 'attachment; filename="devops-interview-sim-data.json"'}
    )


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


@app.post("/api/account/password")
@limiter.limit("5/minute")
async def change_password(request: Request, req: ChangePasswordRequest, user: dict = Depends(require_user)) -> Response:
    if user["is_admin"]:
        # The admin password is ADMIN_PASSWORD in the server's .env and is
        # re-applied on every start, so a change here would not last.
        raise HTTPException(status_code=400, detail="The admin password is set in the server configuration")
    record = get_user_by_id(user["id"])
    if not record["password_hash"]:
        raise HTTPException(status_code=400, detail="This account signs in with Google and has no password")
    if not check_login(req.current_password, record["password_hash"]):
        raise HTTPException(status_code=403, detail="Current password is wrong")
    _validate_new_password(req.new_password)
    token = request.cookies.get(settings.session_cookie_name)
    set_password(user["id"], hash_password(req.new_password), session_key(token) if token else None)
    return Response(status_code=204)


class DeleteAccountRequest(BaseModel):
    # Typed by the user as confirmation; must match the account's email.
    email: str = Field(max_length=254)


@app.post("/api/account/delete")
@limiter.limit("5/minute")
async def delete_account(request: Request, req: DeleteAccountRequest, user: dict = Depends(require_user)) -> Response:
    if user["is_admin"]:
        # It would be recreated from ADMIN_EMAIL on the next start anyway.
        raise HTTPException(status_code=400, detail="The admin account cannot be deleted here")
    if req.email.strip().lower() != user["email"]:
        raise HTTPException(status_code=400, detail="That does not match this account's email")
    delete_user(user["id"])
    out = Response(status_code=204)
    out.delete_cookie(settings.session_cookie_name, path="/")
    return out


# ---------- admin ----------


@app.get("/api/admin/cheatsheet")
async def admin_cheatsheet(admin: dict = Depends(require_admin)) -> list[dict]:
    # Scenario parts are listed as one more topic.
    return full_bank() + ([cheatsheet_category()] if scenarios_available() else [])


@app.get("/api/admin/stats")
async def admin_stats(admin: dict = Depends(require_admin)) -> dict:
    return usage_stats()


# ---------- clean page paths (no .html in the browser) ----------


def _redirect_with_query(request: Request, new_path: str) -> RedirectResponse:
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"{new_path}{query}", status_code=301)


@app.get("/app", include_in_schema=False)
async def serve_app_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "app.html")


@app.get("/app.html", include_in_schema=False)
async def redirect_app_html(request: Request) -> RedirectResponse:
    return _redirect_with_query(request, "/app")


@app.get("/history", include_in_schema=False)
async def serve_history_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "history.html")


@app.get("/history.html", include_in_schema=False)
async def redirect_history_html(request: Request) -> RedirectResponse:
    return _redirect_with_query(request, "/history")


@app.get("/admin", include_in_schema=False)
async def serve_admin_page(admin: dict = Depends(require_admin)) -> FileResponse:
    return FileResponse(
        PRIVATE_DIR / "admin.html", headers={"Content-Security-Policy": ADMIN_CSP}
    )


@app.get("/reset", include_in_schema=False)
async def serve_reset_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "reset.html")


@app.get("/privacy", include_in_schema=False)
async def serve_privacy_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "privacy.html")


@app.get("/status", include_in_schema=False)
async def serve_status_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "status.html")


@app.get("/signin", include_in_schema=False)
async def serve_signin_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "signin.html")


@app.get("/signin.html", include_in_schema=False)
async def redirect_signin_html(request: Request) -> RedirectResponse:
    return _redirect_with_query(request, "/signin")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
