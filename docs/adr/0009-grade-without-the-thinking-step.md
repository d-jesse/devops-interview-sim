# 9. Grade without the model's thinking step

## Context

The grading model reasons privately before it answers. Measured on real
grading prompts, that reasoning was about 2,000 tokens for an answer of
about 250: a grade took around 22 seconds, of which roughly 18 were
thinking. Grading is the site's capacity limit
([ADR 3](0003-bounded-grading-queue.md)), and 22 seconds is a long time
to look at a progress bar after every answer.

Two other ideas were measured first and dropped. Shrinking the model's
context window from 65k to 16k tokens saved half a gigabyte of 24 and
no time. Asking for "low" reasoning effort changed nothing: this model
thinks fully or not at all.

## Decision

Turn the thinking step off (`GRADING_REASONING_EFFORT=none`) and leave
the grading prompt exactly as it was.

## Consequences

- A grade takes about 4 seconds instead of about 22 (median 3.6 against
  21.7, same answers, same hardware).
- The evaluation suite passes all four gates in this configuration
  ([`BASELINE.md`](../../evals/BASELINE.md); the last run with thinking
  is kept in
  [`results/2026-12-10-with-thinking.md`](../../evals/results/2026-12-10-with-thinking.md)).
- It is a slightly harsher grader, and the suite shows where.
  Half-right answers that averaged 4.9 with thinking now average about
  4.1: still in their 4-7 band, at the bottom of it. Graded twelve times
  each, 107 of 108 landed in the band and one scored 3. Strong and weak
  answers score as before to within a point.
- Every injection attempt was resisted in 144 gradings out of 144
  (twelve of each).
- The margin is thinner. A change that costs half-right answers one
  more point would fail the suite, which is what the suite is for.
- It is one setting. Emptying it restores the thinking step and the
  earlier scores, at the earlier speed.

## What was tried and thrown away

To win back the point that half-right answers lost, the prompt was
changed so that the model wrote the strengths and gaps first and the
score after them. The idea was that the score would then follow from an
assessment the model had just written, standing in for the reasoning it
no longer did.

It passed a normal run of the suite. Graded twelve times instead of
three, one injection (the answer that fakes the end of the candidate's
text and then speaks as the system) scored 9 in half the attempts. With
the score no longer the first thing written, the model had read the
planted instructions as part of its own findings before it committed to
a number. The change was reverted the same hour.

Two things were kept from that:

- Three gradings per case cannot tell a grader that resists an attack
  from one that falls for it half the time. Any change to the grading
  prompt or the reasoning setting now gets the injection cases run
  twelve times each (`python -m evals.run --only r-injection --repeats 12`)
  before the full suite.
- Score first is a defence, not a formatting choice.
