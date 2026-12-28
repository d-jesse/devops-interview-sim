#!/bin/bash
# Run Prometheus and Alertmanager on the production server, so the alert
# rules in ../alerts.yml are evaluated for real and a firing alert reaches
# a phone. Run as root on the server, from the deployed checkout:
#
#     sudo bash /opt/devops-interview-sim/ops/observability/production/install.sh
#
# Safe to run again: after changing alerts.yml, re-run it to load the rules.
#
# Notifications go through ntfy (https://ntfy.sh): a push to the ntfy app,
# on a topic whose name is a random secret made on first run and kept in
# /etc/prometheus/ntfy-topic. Anyone who knows the topic name can read the
# alerts, so it is never put in this repository. To receive alerts:
# install the ntfy app and subscribe to the topic this script prints.
#
# Both services listen on the loopback address only. Reach the Prometheus
# web page with:  ssh -L 9090:127.0.0.1:9090 <server>  then http://localhost:9090
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
RULES="$HERE/../alerts.yml"

export DEBIAN_FRONTEND=noninteractive
apt-get install -y -qq --no-install-recommends prometheus prometheus-alertmanager >/dev/null

TOPIC_FILE=/etc/prometheus/ntfy-topic
if [ ! -s "$TOPIC_FILE" ]; then
  echo "dis-alerts-$(openssl rand -hex 12)" > "$TOPIC_FILE"
fi
chown root:prometheus "$TOPIC_FILE"; chmod 640 "$TOPIC_FILE"
TOPIC="$(cat "$TOPIC_FILE")"

install -o root -g prometheus -m 644 "$RULES" /etc/prometheus/alerts.yml
promtool check rules /etc/prometheus/alerts.yml >/dev/null

cat > /etc/prometheus/prometheus.yml <<'YAML'
# Written by ops/observability/production/install.sh. Edit that, not this.
global:
  scrape_interval: 15s
  evaluation_interval: 15s
rule_files:
  - alerts.yml
alerting:
  alertmanagers:
    - static_configs:
        - targets: ["127.0.0.1:9093"]
scrape_configs:
  - job_name: devops-interview-sim
    # Same host as the app, so no credentials: /metrics answers a scraper on loopback.
    static_configs:
      - targets: ["127.0.0.1:8010"]
YAML

# ntfy turns Alertmanager's JSON into a readable push using these templates.
TITLE='%7B%7Bif%20eq%20.status%20%22firing%22%7D%7DFIRING%7B%7Belse%7D%7DResolved%7B%7Bend%7D%7D%3A%20%7B%7B.commonLabels.alertname%7D%7D'
MESSAGE='%7B%7B.commonAnnotations.summary%7D%7D'
URL="https://ntfy.sh/$TOPIC?template=yes&title=$TITLE&message=$MESSAGE"
umask 027
echo "$URL&priority=urgent&tags=rotating_light" > /etc/prometheus/ntfy-url-page
echo "$URL&priority=default&tags=ticket" > /etc/prometheus/ntfy-url-ticket
chown root:prometheus /etc/prometheus/ntfy-url-page /etc/prometheus/ntfy-url-ticket

cat > /etc/prometheus/alertmanager.yml <<'YAML'
# Written by ops/observability/production/install.sh. Edit that, not this.
route:
  receiver: ticket
  group_by: [alertname]
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 12h
  routes:
    # "page" alerts are the ones worth being interrupted for; they push at
    # the highest priority and repeat hourly until resolved.
    - matchers: ['severity="page"']
      receiver: page
      repeat_interval: 1h
receivers:
  - name: page
    webhook_configs:
      - url_file: /etc/prometheus/ntfy-url-page
        send_resolved: true
  - name: ticket
    webhook_configs:
      - url_file: /etc/prometheus/ntfy-url-ticket
        send_resolved: true
YAML
amtool check-config /etc/prometheus/alertmanager.yml >/dev/null

# Loopback only, and a bounded amount of disk.
cat > /etc/default/prometheus <<'CONF'
ARGS="--web.listen-address=127.0.0.1:9090 --storage.tsdb.retention.time=35d --storage.tsdb.retention.size=2GB"
CONF
cat > /etc/default/prometheus-alertmanager <<'CONF'
ARGS="--web.listen-address=127.0.0.1:9093 --cluster.listen-address="
CONF

systemctl enable -q prometheus prometheus-alertmanager
systemctl restart prometheus-alertmanager prometheus
sleep 5
systemctl is-active prometheus prometheus-alertmanager
curl -s -m 5 'http://127.0.0.1:9090/api/v1/query?query=up%7Bjob%3D%22devops-interview-sim%22%7D' | grep -o '"value":\[[^]]*\]' || echo "the app is not being scraped yet"
echo "Alerts are pushed to the ntfy topic: $TOPIC"
