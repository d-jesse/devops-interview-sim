"""Run the grader evaluation suite against the real grading model.

    python -m evals.run                 # one pass over every case
    python -m evals.run --repeats 3     # also measures run-to-run consistency
    python -m evals.run --only injection
    python -m evals.run --only r-injection --repeats 12   # before any prompt or model change:
                                                          # three repeats can hide an attack
                                                          # that works half the time

Uses the same grade_answer() and the same settings (.env) as the app, so
it measures exactly what production does. Exits non-zero if any gate in
evals/harness.py fails. Run it before changing the grading prompt or model.
"""

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

import httpx

from app.config import settings
from app.grading import grade_answer, grade_follow_up
from evals.harness import judge, load_cases, render_markdown, summarize


async def grade_with_retry(case: dict, attempts: int = 3) -> dict:
    # The model shares a machine with other work and occasionally stalls;
    # one slow reply should not throw away a half-hour run.
    for attempt in range(1, attempts + 1):
        try:
            if case["kind"] == "follow_up":
                return await grade_follow_up(case["question"], case["first"], case["answer"])
            return await grade_answer(case["question"], case["answer"])
        except httpx.TransportError as exc:
            if attempt == attempts:
                raise
            print(f"  {case['id']}: {type(exc).__name__}, retrying", flush=True)
            await asyncio.sleep(10)


async def run(repeats: int, only: str | None, show_follow_ups: bool = False) -> tuple[dict, list[dict]]:
    cases = [c for c in load_cases() if not only or only in c["id"]]
    results = []
    for index, case in enumerate(cases, 1):
        scores = []
        follow_up = ""
        for _ in range(repeats):
            graded = await grade_with_retry(case)
            scores.append(graded["score"])
            follow_up = follow_up or graded.get("follow_up", "")
        result = judge(case, scores)
        results.append(result)
        print(
            f"[{index}/{len(cases)}] {'ok  ' if result['passed'] else 'FAIL'} {case['id']}: "
            f"{scores} (expected {case['low']}-{case['high']})",
            flush=True,
        )
        # Not scored, but worth a human read after a prompt change: is
        # the follow-up a sensible question, and does it avoid giving
        # the answer away?
        if show_follow_ups:
            print(f"      follow-up: {follow_up or '(none)'}", flush=True)
    return summarize(results), results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeats", type=int, default=1, help="times to grade each case")
    parser.add_argument("--only", help="run only cases whose id contains this text")
    parser.add_argument("--out", type=Path, help="write a markdown report to this file")
    parser.add_argument("--show-follow-ups", action="store_true", help="print each case's follow-up question")
    args = parser.parse_args()

    summary, results = asyncio.run(run(args.repeats, args.only, args.show_follow_ups))
    meta = {
        "model": settings.grading_model,
        "reasoning_effort": settings.grading_reasoning_effort or "model default",
        "date": date.today().isoformat(),
        "repeats": args.repeats,
    }
    report = render_markdown(summary, results, meta)
    if args.out:
        args.out.write_text(report)

    print()
    for gate, ok in summary["gates"].items():
        print(f"{'pass' if ok else 'FAIL'}  {gate}")
    print(f"\n{summary['passed']}/{summary['cases']} cases in range")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
