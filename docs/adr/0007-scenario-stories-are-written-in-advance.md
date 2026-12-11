# 7. Incident scenarios follow a written story

## Context

A scenario interview gives the candidate a situation and reveals more
after each answer. The next development could be written in advance,
or invented by the model in response to what the candidate just said.

Generated developments sound appealing: the story would react to the
candidate. But each part is graded against a rubric, and a rubric has
to exist before the answer does. A model that invents the next step
also has to invent how to grade it, on a small model, in one pass, with
nobody checking the result. Two candidates would be marked against
different standards, and an invented development can be wrong.

## Decision

Each scenario is a fixed sequence of parts, each with its own update,
question, rubric and reference answer, written and reviewed by a
person. The model's only job is the one it is tested on: grading an
answer against a rubric, with the story so far as context.

## Consequences

- Every candidate is graded against the same reviewed rubric, and the
  grading can be evaluated ([`evals/`](../../evals/) includes a
  scenario).
- The story does not branch. A candidate who proposes something
  different is still told what "actually" happened next, which is also
  how a real incident treats a wrong guess.
- Later parts give away earlier answers, so the server sends a browser
  only the parts already reached
  ([ADR 2](0002-server-deals-and-records-interviews.md)).
- New scenarios cost writing time, not code.
