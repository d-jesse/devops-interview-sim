# 2. The server deals the questions and keeps the score

## Context

The first version sent the browser a list of questions with their ids,
graded each answer on request, and let the browser add up the scores
and post the result to be saved.

That had three problems. The ids were sequential, so the size of the
question bank could be read off them. Anyone could ask for any question
by id and walk the whole bank. And a saved result was whatever the
browser said it was: a perfect score needed one request and no answers.

## Decision

The server picks the questions for an interview and stores which ones
it picked. The browser is given the wording only, and refers to
"question 3 of interview X". Each grade is recorded on the server as it
is given. Saving an interview to history copies the server's record;
nothing the browser sends about scores is used.

Rubrics and reference answers stay on the server and are sent only to
the grading model.

## Consequences

- A saved score is one the grader actually gave to an answer that was
  actually submitted.
- The bank cannot be enumerated and its size is not visible.
- An interview survives a reload or a closed tab, because the server
  can hand its state back.
- It made later features small: grading during an outage, review mode,
  and scenario interviews, where the next part must stay hidden until
  the one before it is answered, all hang off the same record.
- Unsaved interviews have to be cleaned up; they are deleted after 48
  hours.
