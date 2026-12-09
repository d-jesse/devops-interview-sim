# Security

## Reporting a problem

If you find a vulnerability in this code or in the live site at
devopsinterviewsim.com, please report it privately rather than opening a
public issue: message the maintainer on
[LinkedIn](https://www.linkedin.com/in/jessedlouhy/).

Say what you found and how to reproduce it. Please do not run automated
scanners or load tests against the live site: it is one small server
with a single grading backend, and
[`docs/CAPACITY.md`](docs/CAPACITY.md) shows how little it takes to
saturate it. The whole stack runs locally from this repository
(`e2e/serve.py`, or `docker compose up`), which is the right place to
test.

## What is in scope

- Reading grading content (rubrics, reference answers) or learning the
  size of the question bank without admin access.
- Reaching or detecting the admin page without the admin account.
- Reading or changing another user's interviews or account.
- Getting a score recorded that the grader did not give, including by
  prompt injection in an answer.
- Anything that runs script in another visitor's browser.

## How the app defends itself

The README's [Security design](README.md#security-design) section lists
the controls, and each one has a test. The ones most worth attacking:

| Property | Where it is enforced | Where it is tested |
| --- | --- | --- |
| Grading content never leaves the server | `app/question_bank.py`, `app/interviews.py` | `tests/test_question_bank_leakage.py` |
| Admin pages are indistinguishable from missing pages | `app/auth.py`, `not_found_page` in `app/main.py` | `tests/test_admin_gate.py` |
| Scores come from the server's record, not the browser | `app/interviews.py` | `tests/test_attempts.py` |
| An answer cannot instruct the grader | `app/grading.py` | `evals/` (run against the real model), `tests/test_grading.py` |
| Only this app's scripts run | `app/security_headers.py` | `tests/test_security_headers.py`, `e2e/` |
| Sessions cannot be replayed from a database copy | `app/auth.py` | `tests/test_auth.py` |
| Google sign-in cannot take over an account | `app/main.py`, `app/users.py` | `tests/test_google_auth.py` |

Problems found so far are written up in
[`docs/postmortems/`](docs/postmortems/).
