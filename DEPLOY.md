# Deploying to production

This runs the app on a small VPS, reachable at a real domain over
HTTPS, with grading proxied privately over Tailscale to a Mac Studio
(or any other machine) running Ollama. The VPS never talks to Ollama
over the public internet — only over the tailnet.

```
visitor --HTTPS--> Caddy (VPS, :443) --> uvicorn (127.0.0.1:8010) --Tailscale--> Ollama
```

## Prerequisites (you do these — they require an account/payment)

1. A domain name, DNS pointed at the VPS you're about to create.
2. A VPS running Ubuntu 22.04 or 24.04 (Hetzner CX22 or similar — this
   doesn't need much CPU/RAM, it's a thin proxy to Ollama, not the
   thing doing inference).
3. A Tailscale auth key: Tailscale admin console → Settings → Keys →
   Generate auth key. Reusable, short expiry is fine since you only
   need it once to join this VPS to the tailnet.

## 1. Join the VPS to your tailnet

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --authkey=<AUTH_KEY> --hostname=devops-sim-vps
tailscale ip -4   # confirm it got a 100.x address
tailscale ping <ollama-host-tailscale-ip>   # confirm it can reach the Ollama host
```

## 2. Install dependencies

```bash
sudo apt update
sudo apt install -y python3.12-venv git ufw

# Caddy (official repo — gives automatic HTTPS for free)
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install -y caddy
```

## 3. Deploy the app

```bash
sudo useradd --system --create-home --shell /bin/bash deploy
sudo -u deploy git clone https://github.com/<you>/devops-interview-sim.git /opt/devops-interview-sim
cd /opt/devops-interview-sim
sudo -u deploy python3 -m venv .venv
sudo -u deploy .venv/bin/pip install -r requirements.txt
```

The question bank is gitignored on purpose (it holds every rubric and
model answer) — copy it over directly, it's never in the repo:

```bash
scp data/question_bank.json deploy@<vps-ip>:/opt/devops-interview-sim/data/question_bank.json
```

The scenario interviews are the same: `data/scenarios.json` is gitignored
and copied over by hand. It is optional. Without it the app runs and
simply does not offer that kind of interview. Both files are read once at
startup, so restart the service after replacing either.

```bash
scp data/scenarios.json deploy@<vps-ip>:/opt/devops-interview-sim/data/scenarios.json
```

Create `/opt/devops-interview-sim/.env` (copy `.env.example`, then fill
in real values — `OLLAMA_BASE_URL` is the Mac Studio's Tailscale
address, `ADMIN_PASSWORD` should be a real generated secret, not the
placeholder):

```bash
sudo -u deploy cp .env.example .env
sudo -u deploy nano .env
```

## 4. Run it as a service

```bash
sudo cp ops/devops-interview-sim.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now devops-interview-sim
sudo systemctl status devops-interview-sim   # should be active (running)
```

## 5. Front it with Caddy

Edit `ops/Caddyfile`, replacing `yourdomain.com` with the real domain,
then:

```bash
sudo cp ops/Caddyfile /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Point the domain's DNS A record at the VPS's public IP before this
step — Caddy requests the Let's Encrypt cert on first request and
needs the domain to already resolve correctly.

## 6. Lock down the firewall

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80,443/tcp
sudo ufw enable
```

## 7. Verify

```bash
curl -s https://yourdomain.com/api/healthz            # {"status":"ok"}
curl -s https://yourdomain.com/api/healthz/grading     # {"status":"ok"} if Ollama is reachable
```

Then in a browser: load the site, sign up, run a short interview,
confirm grading works, and confirm that admin-only routes return a
plain 404 for a regular account.

## 8. Monitor and back it up

- **Outside-in uptime check.** `.github/workflows/uptime.yml` probes
  `/api/healthz` from GitHub and a failure emails the repository owner.
  It needs the `DEPLOY_HOST` repository variable. It is scheduled for
  every 15 minutes, but GitHub delays and drops scheduled runs on quiet
  repositories, and the run history shows this one firing only a few
  times a day. Treat it as a backstop. For an outage to be noticed in
  minutes, point a dedicated uptime service at `/api/healthz` and
  `/api/healthz/grading`.
- **Status page.** `/status` shows the app and the grading model
  separately. The grading machine and the Tailscale link to it are the
  real single point of failure in this setup, which is why they are
  probed once a minute and shown on their own.
- **Metrics.** `/metrics` answers only to a scraper on the same host.
  `ops/observability/` has the Prometheus config, alert rules, and
  Grafana dashboard.
- **Alerting.** `sudo bash ops/observability/production/install.sh` on the
  server installs Prometheus and Alertmanager, bound to loopback, and
  prints the ntfy topic to subscribe to in the ntfy phone app. Re-run it
  after changing the alert rules.
- **Password-reset email.** Optional. Set `SMTP_HOST`, `SMTP_PORT`,
  `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` and `SITE_URL` in `.env`
  (any provider that offers SMTP) and restart the service. Until then the
  "Forgot your password?" link is not shown and the endpoint is a 404.
- **Backups.** See `ops/backup/README.md` for the daily snapshot timer,
  Litestream replication, and the restore steps.

## Redeploying after a code change

```bash
cd /opt/devops-interview-sim
sudo -u deploy git pull
sudo -u deploy .venv/bin/pip install -r requirements.txt   # if deps changed
sudo systemctl restart devops-interview-sim
```

`data/app.db`, `data/question_bank.json` and `data/scenarios.json` live outside git on the
server and are untouched by `git pull`.
