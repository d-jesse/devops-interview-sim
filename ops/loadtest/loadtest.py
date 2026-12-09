"""Load test: many candidates taking interviews at once.

Each simulated candidate starts an interview and answers every question
the way the browser does: one grade request per answer, and when the
grading line is full (HTTP 503, code "grader_busy") it waits for the
Retry-After the server sent and tries again, up to six times.

While that runs, a separate probe keeps requesting cheap pages to see
whether the rest of the site stays fast when the grader is saturated.

    python ops/loadtest/loadtest.py --base http://127.0.0.1:8011 --candidates 5 15 40

Point it at a test instance (e2e/serve.py), never at production: it is
built to saturate the grader.
"""

import argparse
import asyncio
import random
import statistics
import time

import httpx

BUSY_RETRIES = 6


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))]


async def candidate(client: httpx.AsyncClient, questions: int, stats: dict) -> None:
    dealt = (
        await client.post("/api/interview", json={"category_ids": stats["categories"], "length": questions})
    ).json()
    for position in range(len(dealt["questions"])):
        # Reading the question and typing an answer.
        await asyncio.sleep(random.uniform(*stats["think"]))
        started = time.monotonic()
        body = {"interview_id": dealt["interview_id"], "position": position, "answer": "an answer under load"}
        for attempt in range(BUSY_RETRIES + 1):
            resp = await client.post("/api/grade", json=body)
            if resp.status_code == 200:
                stats["graded"].append(time.monotonic() - started)
                if attempt:
                    stats["graded_after_retry"] += 1
                break
            if resp.status_code == 503 and resp.json().get("code") == "grader_busy":
                stats["busy_responses"] += 1
                # How fast the refusal came back matters: a full line
                # must be turned away at once, not after a timeout.
                stats["busy_latency"].append(resp.elapsed.total_seconds())
                # Same policy as the browser: the server's Retry-After
                # plus up to half again, so refused clients spread out.
                wait = float(resp.headers.get("Retry-After", 20)) * (1 + random.random() * 0.5)
                await asyncio.sleep(wait * stats["retry_scale"])
                continue
            stats["errors"] += 1
            break
        else:
            stats["gave_up"] += 1


async def probe(client: httpx.AsyncClient, stats: dict, stop: asyncio.Event) -> None:
    while not stop.is_set():
        started = time.monotonic()
        status = (await client.get("/api/status")).json()
        stats["probe_latency"].append(time.monotonic() - started)
        stats["max_waiting"] = max(stats["max_waiting"], status["grader"]["waiting"])
        await asyncio.sleep(0.2)


async def run_level(base: str, candidates: int, questions: int, retry_scale: float, think: tuple) -> dict:
    stats = {
        "graded": [], "busy_latency": [], "probe_latency": [],
        "graded_after_retry": 0, "busy_responses": 0, "gave_up": 0, "errors": 0, "max_waiting": 0,
        "retry_scale": retry_scale, "think": think,
    }
    limits = httpx.Limits(max_connections=candidates + 5)
    async with httpx.AsyncClient(base_url=base, timeout=600, limits=limits) as client:
        stats["categories"] = [c["id"] for c in (await client.get("/api/categories")).json()]
        stop = asyncio.Event()
        prober = asyncio.create_task(probe(client, stats, stop))
        started = time.monotonic()
        await asyncio.gather(*(candidate(client, questions, stats) for _ in range(candidates)))
        stats["wall_seconds"] = time.monotonic() - started
        stop.set()
        await prober
    return stats


def report(candidates: int, stats: dict) -> str:
    graded = stats["graded"]
    return (
        f"| {candidates} | {len(graded)} | {stats['gave_up']} | {stats['errors']} | "
        f"{statistics.median(graded) if graded else float('nan'):.1f}s | {percentile(graded, 95):.1f}s | "
        f"{stats['max_waiting']} | {stats['busy_responses']} | "
        f"{percentile(stats['busy_latency'], 95) * 1000:.0f} ms | "
        f"{percentile(stats['probe_latency'], 95) * 1000:.0f} ms | "
        f"{len(graded) / stats['wall_seconds']:.2f}/s |"
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="base URL of a TEST instance")
    parser.add_argument("--candidates", type=int, nargs="+", default=[5, 15, 40])
    parser.add_argument("--questions", type=int, default=4)
    parser.add_argument("--think", type=float, nargs=2, default=[0, 0], metavar=("MIN", "MAX"),
                        help="seconds a candidate spends on each question before submitting")
    parser.add_argument("--retry-scale", type=float, default=1.0,
                        help="multiply the server's Retry-After by this (use <1 with a sped-up grader)")
    args = parser.parse_args()
    if "devopsinterviewsim.com" in args.base:
        raise SystemExit("Refusing to load test production.")

    print("| Candidates | Graded | Gave up | Errors | Median wait | p95 wait | Deepest line | "
          "Busy refusals | p95 refusal time | p95 status page | Throughput |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for candidates in args.candidates:
        stats = await run_level(args.base, candidates, args.questions, args.retry_scale, tuple(args.think))
        print(report(candidates, stats), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
