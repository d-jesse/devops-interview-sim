# 1. Grade with a model on our own hardware

## Context

Every answer has to be read and scored by a language model. The two
ways to get one are a hosted API, paid per answer, or a model running
on a machine we already own.

A hosted API is faster, runs many answers at once, and is always up.
It also turns every visitor into a cost, with no ceiling: a public
site with free use and no sign-in requirement can be made to spend
money by anyone with a loop.

## Decision

Grade with an open model served by Ollama on a machine at home. The
web server reaches it over Tailscale; it has no public address.

## Consequences

- The cost per answer is zero and cannot be driven up from outside.
- Answers never leave hardware we control.
- The model handles one answer at a time, in about 15 seconds at the
  time of this decision (about 4 since
  [ADR 9](0009-grade-without-the-thinking-step.md)). That
  limit shapes the rest of the design: the waiting line
  ([ADR 3](0003-bounded-grading-queue.md)) and the published capacity
  figures ([`CAPACITY.md`](../CAPACITY.md)).
- A home machine sleeps, restarts and loses its network. The site has
  to work without it ([ADR 4](0004-accept-answers-during-a-grader-outage.md)),
  and the grader gets its own, lower, availability objective
  ([`SLO.md`](../SLO.md)).
- A smaller model is easier to talk out of its instructions. Grading
  quality and resistance to prompt injection are tested, not assumed
  ([`evals/`](../../evals/)).
