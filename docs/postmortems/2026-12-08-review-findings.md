# Review findings: an open redirect and an over-trusted model

| | |
| --- | --- |
| Found | 2026-12-08, by reading the code and by an independent review of a day's changes |
| Fixed in production | The same day |
| Impact | None observed. Both needed a crafted link or a manipulated model reply |

Neither of these was an incident. They are written up because both are
mistakes that looked finished, passed their tests, and were still wrong.

## 1. The sign-in redirect could leave the site, twice

After signing in, the page sends the browser to the address in `?next=`.
The check was "starts with `/`". `//example.com` starts with `/`, and a
browser reads it as another site, so a link to the real sign-in page
could hand a just-signed-in visitor to an attacker's page.

**First fix:** reject `//` and `/\`. A unit test and a browser test were
added, and both passed.

**Still wrong.** Browsers remove tabs and newlines from a URL before
parsing it, so `/<tab>/example.com` passed the check and then became
`//example.com`. An independent review found this a few hours later.

**Second fix:** stop predicting what the browser will do with a string.
The page now asks the browser's own URL parser where `next` points and
follows it only if the result is this site. The server-side check, used
for Google sign-in, also rejects control characters.

**Lesson.** A blocklist of dangerous prefixes is a guess about a parser
someone else wrote. The first fix had tests, but only for the cases
already thought of. The durable fix was to use the same parser as the
thing being protected.

## 2. The grader's reply was passed through as-is

The app asks the model for a JSON object and used whatever came back:
it clamped the score and filled in missing fields, but kept every other
key and never checked types.

Two consequences, both confirmed by running the code:

- **Extra keys were stored.** A reply containing a `follow_up_result`
  key was saved with the grade, and the app then treated the follow-up
  as already answered and showed that content as a graded follow-up. A
  candidate who can steer the model (see the
  [prompt-injection postmortem](2026-12-06-grader-prompt-injection.md))
  could plant a follow-up score the grader never gave. The question's
  own score and the interview average were not affected.
- **Wrong types broke pages.** A reply with `"strengths": "one thing"`
  instead of a list made the feedback renderer throw, and once saved,
  made that account's history page fail to render. No attacker needed:
  models do this by themselves now and then.

**Fix:** the result is now built field by field from a fixed list, with
each field forced to its type and capped in length. Anything else the
model sends is dropped. The two places that put a follow-up score into
a page coerce it to a number first.

**Lesson.** The prompt-injection work treated the candidate's answer as
untrusted and stopped there. But the model's output is downstream of
that answer, so it is untrusted for the same reason. The boundary
belongs after the model, not only before it.

## What changed in how the work is done

- A change that touches authentication, redirects, or the grading path
  gets a second, independent review before it is called done. The
  first redirect fix shows what self-review misses.
- Browser tests now run in Chromium, Firefox and WebKit, because one of
  the review's other findings (a response header that only some
  browsers act on) would never show up in a single engine.
- The injection cases in [`evals/`](../../evals/) score the grader's
  number. They do not check the shape of its reply; the parser's unit
  tests now do.

## Addendum: the second review, the same day

The outage handling (answers accepted while the grader is down, graded
when it returns) went through the same independent review before this
was written. It found three things worth recording, all fixed before
anyone depended on the feature:

- **The retry loop defeated its own retry limit.** A failing answer was
  retried immediately, so a grader that was reachable but not yet
  answering properly, which is exactly its state just after an outage,
  would use all five tries of every waiting answer within milliseconds
  and abandon them all. Tries were also counted when the line was full
  and the grader never saw the answer. Now each answer gets one try per
  pass, and only a real failure by the grader counts.
- **A timer outlived its screen.** The results page checks back for
  waiting answers. Nothing stopped that check when the next interview
  began, so it could fire mid-interview, redraw the results page, and
  save a half-finished interview. The timer is now tied to the interview
  it was started for, and the server no longer treats a saved interview
  as frozen.
- **A convenience that acted without asking.** A finished interview was
  saved automatically to whichever account signed in next on that
  browser. It is now offered instead.

The unit and browser tests passed before each of these was fixed. What
the review brought was a reader asking "what happens on the path the
tests do not take".
