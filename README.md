# DevOps Interview Sim

[![CI](https://github.com/d-jesse/devops-interview-sim/actions/workflows/ci.yml/badge.svg)](https://github.com/d-jesse/devops-interview-sim/actions/workflows/ci.yml)

**Live: [devopsinterviewsim.com](https://devopsinterviewsim.com)**

Free-form mock DevOps/SRE interviews graded by an AI agent. You pick the
topics and a length, type each answer the way you would say it out loud,
and get a score with specific strengths and gaps, graded against a
hand-written rubric and reference answer rather than keyword matching.

Topics: Linux and shell, Docker, Kubernetes, CI/CD, cloud infrastructure,
Terraform, monitoring, security, scenario questions, leadership, and
platform engineering.

## Architecture

```mermaid
flowchart LR
    V[Visitor] -->|HTTPS| C[Caddy<br/>auto TLS]
    subgraph VPS[Hetzner VPS]
        C -->|127.0.0.1:8010| A[FastAPI + uvicorn<br/>systemd service]
        A --> D[(SQLite<br/>users, sessions, history)]
        A --> Q[Question bank<br/>rubrics + reference answers]
    end
    A -->|Tailscale, private| O[Ollama on a Mac Studio<br/>grading model]
```

- **Frontend:** static HTML and vanilla JS, no build step.
- **Backend:** FastAPI. SQLite for accounts, sessions, and attempt history.
  Passwords are bcrypt-hashed; sessions are HttpOnly, Secure cookies.
- **Grading:** the backend builds a prompt from the question, its rubric,
  the reference answer, and the candidate's answer, sends it to a model
  served by Ollama on separate hardware, and parses the structured verdict.
  The inference host is reachable only over Tailscale and is never exposed
  to the internet.
- **Edge:** Caddy terminates TLS and reverse-proxies to uvicorn, which
  listens on loopback only.

## Security design

- **Grading content never leaves the server.** Rubrics and reference
  answers are used only inside the grading prompt. The question bank file
  is gitignored and deployed out of band, so it is not in this repo or its
  history.
- **The browser never holds the question bank.** The server deals a random
  set for each interview; there is no endpoint that lists every question.
- **Rate limiting** per client IP on login, registration, interview start,
  and grading. uvicorn trusts `X-Forwarded-For` only from Caddy on loopback.
- **No secrets with defaults.** The app refuses to start if the admin
  credentials or inference URL are missing, instead of falling back to a
  known value.
- **Host hardening:** key-only SSH, ufw (22/80/443 only), fail2ban,
  unattended upgrades, and a sandboxed systemd unit running as an
  unprivileged user.
- **Errors stay generic.** A grading backend failure returns a plain
  "temporarily unavailable" message, never the internal exception.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite runs against a small fixture bank in `tests/fixtures/`, so it
needs neither the real question bank nor a running model. It covers
authentication, rate limiting, per-user data isolation, grading response
parsing and error handling, and the security properties above, including
checks that no public response or static file exposes grading content.

## CI/CD

| Workflow | Trigger | What it does |
| --- | --- | --- |
| [`ci.yml`](.github/workflows/ci.yml) | every push and pull request | compile check, full test suite, `pip-audit` (dependency CVEs), `bandit` (static analysis) |
| [`deploy.yml`](.github/workflows/deploy.yml) | manual | reruns CI, then deploys over SSH and verifies the live health endpoint |

Deploys are a deliberate manual trigger because this is a single
production host. The pipeline's SSH key belongs to an unprivileged user
whose only sudo right is restarting this one service.

## Infrastructure as code

- [`terraform/`](terraform/) declares the Hetzner Cloud server, firewall,
  and SSH key.
- [`ansible/`](ansible/) configures the host: hardening, Caddy, the
  service user, the Python environment, and the systemd unit. It has been
  dry-run against the production server to confirm it matches reality.

Each directory's README states exactly what has and has not been applied
to the live server.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # set OLLAMA_BASE_URL, ADMIN_EMAIL, ADMIN_PASSWORD
uvicorn app.main:app --reload --port 8010
```

You need a question bank at `data/question_bank.json`. The fixture at
`tests/fixtures/question_bank.sample.json` shows the format and works as a
starting point. Then open http://localhost:8010.

See [`DEPLOY.md`](DEPLOY.md) for the manual production setup that the
Ansible playbook now codifies.

---

Built by [Jesse Dlouhy](https://www.linkedin.com/in/jessedlouhy/).
