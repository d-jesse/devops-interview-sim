# Runbook

What to do when something is wrong with the live site. Each section
starts from a symptom or an alert name from
[`ops/observability/alerts.yml`](../ops/observability/alerts.yml).

The system has two parts that fail independently:

- **The website**: one VPS running Caddy and the app (`devops-interview-sim`
  systemd service, SQLite database in `data/app.db`).
- **The grader**: an Ollama model on separate hardware, reached from the
  VPS over Tailscale. When it is down the site stays up and says so.

## Where alerts come from

Prometheus and Alertmanager run on the VPS (`systemctl status prometheus
prometheus-alertmanager`) and push to the ntfy app on the owner's phone.
The topic name is in `/etc/prometheus/ntfy-topic` on the server.

- See what is firing: `ssh -L 9090:127.0.0.1:9090 root@<vps>` and open
  `http://localhost:9090/alerts`.
- After editing `ops/observability/alerts.yml` and deploying, load the
  new rules: `sudo bash /opt/devops-interview-sim/ops/observability/production/install.sh`.
- Send a test push: `amtool --alertmanager.url=http://127.0.0.1:9093 alert add TestAlert severity=ticket --annotation='summary="Test from the runbook"'`
  (it clears by itself after five minutes).
- No pushes at all for a long time is not proof of health. Check the
  two services are active.

## First two minutes

```bash
curl -s https://devopsinterviewsim.com/api/healthz          # website + running commit
curl -s https://devopsinterviewsim.com/api/healthz/grading  # grader, probed live
curl -s https://devopsinterviewsim.com/api/status | head -c 200
```

| `healthz` | `healthz/grading` | Go to |
| --- | --- | --- |
| fails | (anything) | [Website down](#website-down-appdown) |
| ok | 503 | [Grader offline](#grader-offline-graderoffline) |
| ok | ok, but users report errors | [Grading errors](#grading-errors-gradingfailures) |
| ok | ok, but slow | [Slow or backed-up grading](#slow-or-backed-up-grading-gradingslow-gradingqueuebacklog) |

On the server, the two commands that answer most questions:

```bash
systemctl status devops-interview-sim caddy --no-pager
journalctl -u devops-interview-sim -n 100 --no-pager
```

## Website down (`AppDown`)

1. **Is the service running?** `systemctl is-active devops-interview-sim`.
   If it is `failed`, the reason is at the end of
   `journalctl -u devops-interview-sim -n 50`. The app refuses to start
   without `OLLAMA_BASE_URL`, `ADMIN_EMAIL` and `ADMIN_PASSWORD` in
   `.env`, and says which one is missing.
2. **Did it break right after a deploy?** Roll back first, investigate
   second. See [Roll back a deploy](#roll-back-a-deploy).
3. **Service is active but the site does not answer?** Test each hop:
   ```bash
   curl -s http://127.0.0.1:8010/api/healthz     # the app, bypassing Caddy
   systemctl is-active caddy
   journalctl -u caddy -n 50 --no-pager          # TLS renewal problems show here
   sudo ufw status                               # 80 and 443 must be allowed
   ```
4. **Disk full?** `df -h /`. SQLite cannot write when the disk is full
   and the app will return 500s. The usual culprits are the journal
   (`journalctl --vacuum-size=200M`) and old snapshots in
   `/var/backups/devops-interview-sim` (14 are kept by design).

## Grader offline (`GraderOffline`)

Users see a banner on the start screen and `/status` shows the outage.
Interviews still work: answers are stored (`pending_grades` table) and
graded automatically, oldest first, once the grader is reachable again.
Follow-up questions are unavailable until then. So this is urgent in
proportion to how long people have been waiting, not an emergency:

```bash
sudo -u deploy python3 -c "import sqlite3; print(sqlite3.connect('/opt/devops-interview-sim/data/app.db').execute('select count(*), min(created_at) from pending_grades').fetchone())"
```

Each waiting answer is tried at most once per 30-second pass. A full
line or an unreachable grader does not count as a try. An answer the
grader takes and fails on five times is left alone, shown to its owner
as failed, and removed with its interview after 48 hours; `journalctl -u devops-interview-sim | grep "Deferred grading failed"`
shows why.

1. **From the VPS, can the grader be reached at all?**
   ```bash
   tailscale status | head            # is the grading machine listed and not "offline"?
   curl -s -m 5 "$(grep ^OLLAMA_BASE_URL= /opt/devops-interview-sim/.env | cut -d= -f2)/api/tags" | head -c 200
   ```
2. **Machine offline in Tailscale:** it is asleep, powered off, or lost
   its network. Wake it or restore its network. Nothing on the VPS needs
   changing; the app's monitor notices within a minute of recovery.
3. **Machine online but the request fails:** Ollama is not running or is
   listening on loopback only. On the grading machine:
   ```bash
   ollama ps                          # is the server up, is the model loaded?
   launchctl getenv OLLAMA_HOST       # must not be loopback-only, or Tailscale traffic is refused
   ```
4. **VPS lost Tailscale:** `sudo tailscale up` on the VPS. The app reaches
   the grader by its Tailscale address, so no restart is needed.

The app marks the grader down after a failed connection and re-probes
every 60 seconds. There is no manual "mark it up" step.

## Grading errors (`GradingFailures`)

The grader answers, but the app cannot use the answer (HTTP 502 to the
user, `outcome="error"` in metrics).

1. `journalctl -u devops-interview-sim --since -30min | grep "Grading failed"`
   shows the reason for each one.
2. **"No JSON object found":** the model returned prose instead of the
   required JSON. If it is a one-off, ignore it. If it is every request,
   the model on the grading machine was changed or updated:
   `ollama list` there and compare with `GRADING_MODEL`.
3. **Timeouts (`ReadTimeout`):** the model is being evicted and reloaded
   between requests, or the machine is busy with other work. `ollama ps`
   shows what is loaded and for how long.
4. After any change to the model or the prompt, run the grader
   evaluation before trusting scores again:
   `python -m evals.run --repeats 3`. See [`evals/`](../evals/).

## Answers from an outage not being graded (`DeferredAnswersNotDraining`, `DeferredAnswersAbandoned`)

The grader is back, but answers saved during the outage are still
waiting, or some were given up on.

1. `journalctl -u devops-interview-sim --since -1h | grep -i "deferred"`
   shows each failure and its reason.
2. **Not draining, no errors logged:** live answers are filling the line,
   and waiting answers only go when it has room. This clears by itself
   as traffic drops.
3. **Errors on every try:** the grader is reachable but not answering
   properly. Treat it as [Grading errors](#grading-errors-gradingfailures).
4. **Abandoned answers:** each one failed five times. They are not
   retried automatically. To give them another chance once the cause is
   fixed:
   ```bash
   sudo -u deploy sqlite3 /opt/devops-interview-sim/data/app.db "UPDATE pending_grades SET attempts = 0"
   ```
   The worker picks them up within 30 seconds.

## Slow or backed-up grading (`GradingSlow`, `GradingQueueBacklog`)

One answer is graded at a time; others wait in a line of at most 12, and
anyone past that is told to retry. A backlog means answers are arriving
faster than the grader clears them, or each one is taking far longer
than the usual 4 seconds (about 22 if `GRADING_REASONING_EFFORT` is not
`none`).

1. `curl -s https://devopsinterviewsim.com/api/status` shows `waiting`
   and `in_flight` right now.
2. **Each grade is slow:** check the grading machine (`ollama ps`, CPU
   and memory pressure). Another model loaded alongside the grading
   model is the usual cause.
3. **Real traffic:** this is the design working. The line is bounded on
   purpose so a burst cannot take the site down. Raising
   `GRADING_MAX_WAITING` lengthens waits; raising `GRADING_CONCURRENCY`
   only helps if the grading machine can really run answers in parallel
   (`OLLAMA_NUM_PARALLEL`).
4. **One client hammering it:** grading is limited to 20 requests a
   minute per address. Look for the address in
   `journalctl -u devops-interview-sim | grep "POST /api/grade"` and
   block it with `sudo ufw deny from <address>` if it is abusive.

## Error budget burning (`ErrorBudgetBurnFast`, `ErrorBudgetBurnSlow`)

Requests are failing with 5xx faster than the availability objective
allows ([`SLO.md`](SLO.md)). `Fast` pages: at this rate the month's
budget is gone in days, so treat it as an outage. `Slow` is a ticket: a
small share of requests has been failing for hours, which nobody will
report but which adds up. Look at it the same working day.

How bad, in Prometheus: `slo:http_error_ratio:rate1h / 0.005` is the
burn rate (1 means the budget lasts exactly 30 days).

1. Which route? In Prometheus:
   `sum by (path, status) (rate(http_requests_total{status=~"5.."}[5m]))`.
   Without Prometheus, `journalctl -u devops-interview-sim --since -15min | grep '" 5'`.
2. Only `/api/grade`: this is a grader problem, see the sections above.
3. Everything: database trouble. Check disk space, then
   `sudo -u deploy python3 -c "import sqlite3; print(sqlite3.connect('/opt/devops-interview-sim/data/app.db').execute('pragma integrity_check').fetchone())"`.
   Anything other than `ok` means restore from backup, below.

## Roll back a deploy

The deploy workflow does this by itself when the new version fails its
health check. To do it by hand:

```bash
ssh deploy@<host>
cd /opt/devops-interview-sim
cat ~/.dis-previous-release          # the commit that was running before the last deploy
git reset --hard "$(cat ~/.dis-previous-release)"
source .venv/bin/activate && pip install -q -r requirements.txt
sudo systemctl restart devops-interview-sim
curl -s http://127.0.0.1:8010/api/healthz    # confirm the version reported is the old one
```

Schema changes so far have all been additive (new tables), so an older
version of the code runs against a newer database without a restore.
One caveat: rolling back past the commit that began storing sessions
hashed signs everyone out, because the older code looks sessions up by
their raw value. Nothing else is lost.

## Restore the database

Full instructions, including restoring to a point in time, are in
[`ops/backup/README.md`](../ops/backup/README.md). The short version for
"the database is corrupt or something was deleted":

```bash
ls -lt /var/backups/devops-interview-sim/        # daily snapshots, newest first
sudo systemctl stop devops-interview-sim
cd /opt/devops-interview-sim/data
sudo -u deploy mv app.db app.db.broken           # keep the evidence
sudo rm -f app.db-wal app.db-shm
sudo -u deploy sh -c 'gunzip -c /var/backups/devops-interview-sim/app-<STAMP>.db.gz > app.db'
sudo systemctl start devops-interview-sim
```

## Routine operations

| Task | How |
| --- | --- |
| Deploy | Run the `Deploy` workflow in GitHub Actions. It reruns CI first. |
| Update the question bank | `scp` the new `question_bank.json` to `data/`, `chown deploy:deploy`, `chmod 640`, restart the service. It is never committed. |
| Update the incident scenarios | The same, with `scenarios.json`. The file is checked when it is loaded: if it is malformed the service logs "scenario mode is off" and carries on without that mode, so read the log after the restart. |
| Rotate the admin password | Change `ADMIN_PASSWORD` in `.env`, restart the service. |
| See who is in line for the grader | `curl -s localhost:8010/api/status` |
| Read metrics on the box | `curl -s localhost:8010/metrics` (not reachable from outside) |
| Take a snapshot now | `sudo systemctl start dis-snapshot.service` |
| Check the snapshot timer | `systemctl list-timers dis-snapshot.timer` |
