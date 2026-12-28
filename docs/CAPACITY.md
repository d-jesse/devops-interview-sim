# Capacity

How many people can use the site at once, measured rather than guessed.

## The constraint

Everything except grading is cheap: pages are static files and the API
calls are single SQLite queries. The limit is the grading model, which
handles **one answer at a time**. When this was measured an answer
took about **15 seconds**: 4 answers a minute, no matter how many
people are waiting.

Since then the model's thinking step has been turned off
([ADR 9](adr/0009-grade-without-the-thinking-step.md)), and a grade
takes about 4 seconds (median 3.6 over twelve answers). The table below
was measured at 15 seconds per answer and has not been re-run, so it
now understates what the site can carry by roughly a factor of four.

The app is built around that limit instead of pretending it is not
there:

- Answers wait in a first-in, first-out line of at most 12
  (`GRADING_MAX_WAITING`), and the browser shows each person their place
  in it.
- Past 12, an answer is refused immediately with "try again shortly" and
  a `Retry-After`. The browser retries by itself, with random jitter so
  refused clients do not all come back at the same instant.
- Nothing else on the site depends on the grader, so pages and the
  status endpoint stay fast while it is saturated.

## Measured

[`ops/loadtest/loadtest.py`](../ops/loadtest/loadtest.py) simulates
candidates taking an interview the way the browser does, including the
retry behaviour. Each one spends 1 to 3 minutes on a question, submits,
waits for the grade, and moves on.

The run below used the real app with a stand-in grader, and with time
compressed 10x so it finishes in minutes: the stand-in takes 1.5 seconds
per answer and candidates think for 6 to 18 seconds. The figures in the
table are converted back to real time (multiplied by 10), except the two
millisecond columns, which are as measured.

| Candidates at once | Answers graded | Answers given up on | Median wait for a grade | 95th percentile wait | Deepest line | Refusals (line full) | Refusal response time | Status page response time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | 20 of 20 | 0 | 15 s | 27 s | 1 | 0 | – | 10 ms |
| 10 | 40 of 40 | 0 | 35 s | 67 s | 5 | 0 | – | 10 ms |
| 20 | 80 of 80 | 0 | 2 min 57 s | 3 min 23 s | 12 (full) | 8 | 10 ms | 10 ms |
| 40 | 101 of 160 | 59 | 3 min 58 s | 5 min 42 s | 12 (full) | 631 | 10 ms | 9 ms |

"Given up on" means the browser's six automatic retries all found the
line full. The person sees a message and can submit again by hand; the
answer they typed is still in the box.

## Reading it

- **Up to about 8 people at once is comfortable.** One candidate
  produces an answer roughly every two minutes, and the grader clears
  four a minute, so around eight candidates keep it fully busy. At 5
  nobody waits for anyone else; at 10 the typical wait roughly doubles
  but stays about a minute.
- **At 20 the line is full most of the time.** Everything still gets
  graded, but a three-minute wait per answer is a poor experience.
- **At 40 the system sheds load.** Over a third of answers are turned
  away after retrying for two to three minutes. It degrades the way it was meant
  to: refusals come back in 10 ms, the status page still answers in 10
  ms, there are no errors or timeouts, and throughput stays at the
  grader's maximum rather than collapsing.

The first version of the retry logic had every refused browser wait
exactly the `Retry-After` and try again, so clients refused together
came back together. An earlier run of this test made that visible, and
the random jitter was added because of it.

## Raising the ceiling

In order of cost:

1. **Run answers in parallel on the grading machine.** Set
   `OLLAMA_NUM_PARALLEL` there and `GRADING_CONCURRENCY` here to match.
   Capacity scales with it as long as the machine has the memory; each
   answer gets slower, so measure rather than assume.
2. **A faster model.** Per-answer time is the whole constraint. Any
   candidate model has to pass the [evaluation suite](../evals/) first,
   which is the reason that suite exists.
3. **A second grading machine**, with the queue choosing between them.
   Not built: the single line in `app/grading_queue.py` assumes one
   backend.

A longer line (`GRADING_MAX_WAITING`) is not on this list. It converts
refusals into longer waits without grading anything faster.

## Reproduce

```bash
E2E_PORT=8015 E2E_GRADE_SECONDS=1.5 python e2e/serve.py &
python ops/loadtest/loadtest.py --base http://127.0.0.1:8015 \
  --candidates 5 10 20 40 --think 6 18 --retry-scale 0.1
```

The script refuses to run against the production hostname.
