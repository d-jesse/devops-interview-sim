import json
import random
from functools import lru_cache

from app.config import settings
from app.scenarios import find_stage

MAX_INTERVIEW_LENGTH = 25


@lru_cache
def load_bank() -> dict:
    with open(settings.question_bank_path) as f:
        return json.load(f)


def public_categories() -> list[dict]:
    """Category ids and names only. No questions: sending the whole bank to
    the browser would let anyone read and count it from dev tools."""
    return [{"id": cat["id"], "name": cat["name"]} for cat in load_bank()["categories"]]


def sample_questions(category_ids: set[str], length: int) -> list[dict]:
    """A random set of at most `length` questions (capped at
    MAX_INTERVIEW_LENGTH) from the given categories, without rubric or
    model_answer. The ids are for the server's own interview record and
    are stripped before the set is sent to a browser."""
    pool = [
        {"id": q["id"], "prompt": q["prompt"], "category": cat["name"]}
        for cat in load_bank()["categories"]
        if cat["id"] in category_ids
        for q in cat["questions"]
    ]
    count = min(length, MAX_INTERVIEW_LENGTH, len(pool))
    return random.sample(pool, count)


def full_bank() -> list[dict]:
    """Categories with rubric + model_answer intact — admin eyes only."""
    return load_bank()["categories"]


def find_question(question_id: str) -> dict | None:
    bank = load_bank()
    for cat in bank["categories"]:
        for q in cat["questions"]:
            if q["id"] == question_id:
                return {**q, "category": cat["name"], "category_id": cat["id"]}
    # Not in the bank: it may be one part of a scenario interview.
    return find_stage(question_id)


# A latest score below this puts a question on the user's review list.
REVIEW_BELOW = 7


def review_questions(latest_scores: list[dict], length: int | None = None) -> list[dict]:
    """Questions worth another try, lowest score first: those where the
    user's latest score is under REVIEW_BELOW and the question is still
    in the bank. Same shape as sample_questions()."""
    by_prompt = {
        q["prompt"]: {"id": q["id"], "prompt": q["prompt"], "category": cat["name"]}
        for cat in load_bank()["categories"]
        for q in cat["questions"]
    }
    due = [
        by_prompt[entry["prompt"]]
        for entry in sorted(latest_scores, key=lambda e: e["score"])
        if entry["score"] < REVIEW_BELOW and entry["prompt"] in by_prompt
    ]
    if length is None:
        return due
    return due[: min(length, MAX_INTERVIEW_LENGTH)]
