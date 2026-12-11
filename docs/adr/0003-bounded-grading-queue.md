# 3. A short waiting line, and a clear refusal when it is full

## Context

The grader takes one answer at a time
([ADR 1](0001-self-hosted-grading-model.md)). When several people
submit together, something has to decide what the others see.

Sending them all to the model makes every answer slow and eventually
times all of them out. An unbounded line accepts everyone and then
makes the last person wait ten minutes without knowing why.

## Decision

Answers wait in a first-in, first-out line of at most 12. The browser
is told its place and shows it. Past 12, an answer is refused
immediately with a `Retry-After`, and the browser retries by itself
with random jitter so that refused clients do not all return at once.

## Consequences

- The longest wait is bounded and visible: 12 places at about 15
  seconds each.
- Overload looks like "busy, retrying" instead of a spinner that never
  ends.
- The limit is a number that was measured
  ([`CAPACITY.md`](../CAPACITY.md)), so it can be revisited when the
  hardware or the model changes.
- Nothing else on the site passes through the line, so pages and the
  status endpoint stay fast while grading is saturated.
