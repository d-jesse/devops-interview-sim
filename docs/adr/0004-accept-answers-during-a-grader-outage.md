# 4. Keep taking answers when the grader is down

## Context

The grading machine is the least reliable part of the system and the
only part the site cannot restart for itself. If an interview needs it
at every step, the site is exactly as available as one home computer.

## Decision

A background probe checks the grader once a minute, so an outage is
known before anyone submits. While it is down, answers are accepted,
stored, and the candidate moves on. A worker grades the stored answers
through the normal line when the grader returns, and a saved interview
fills in as that happens.

## Consequences

- Someone practising at night is not sent away because a machine went
  to sleep.
- Candidates are told the truth: a banner says grading is delayed, and
  the status page shows the site and the grader separately.
- There is more state to look after: answers waiting, answers the
  grader failed on repeatedly, and a worker that can itself get stuck.
  Each has a metric, an alert and a runbook entry.
- "Graded immediately" becomes something to measure and set an
  objective for ([`SLO.md`](../SLO.md)).
