# Service level objectives

What "working" means for this site, as numbers, and how the alerts
follow from them. The rules are in
[`ops/observability/alerts.yml`](../ops/observability/alerts.yml) and
their unit tests in
[`alerts_test.yml`](../ops/observability/alerts_test.yml).

## Objectives

| | What is measured | Objective over 30 days | Budget |
| --- | --- | --- | --- |
| **Site availability** | Share of HTTP requests that do not end in a 5xx, grading endpoints excluded | 99.5% | 1 request in 200, or about 3.6 hours of full outage |
| **Immediate grading** | Share of submitted answers graded there and then (not refused, failed, or put aside for later) | 95% | 1 answer in 20, or about 36 hours of grader downtime |
| **Grading speed** | 95th percentile time for the model to grade one answer | under 90 seconds | watched by `GradingSlow` |

These are deliberately modest. The site is one small server, and the
grading model is one machine in a home, reached over a VPN. Promising
99.99% on that would be a number nobody intends to keep. The design
works with the weaker grader objective instead of hiding it: when the
grader is down, answers are accepted and graded later, and the rest of
the site does not depend on it.

Grading requests are left out of site availability for the same reason.
A grader outage should spend the grader's budget, not make the site's
number meaningless.

Measurements come from the app's own request counters. That cannot see
the server being off or unreachable, so availability from the outside
is covered separately by `AppDown` and by a scheduled probe from
GitHub ([`uptime.yml`](../.github/workflows/uptime.yml)). GitHub runs
schedules on a best-effort basis, so that probe is a backstop and not
an alarm; a proper outside monitor is the known gap.

## Alerts

The alert this replaced was "more than 5% of requests failing for five
minutes". It catches an outage and nothing else: a steady 2% error
rate, four times what the objective allows, would never fire it.

The alerts now ask a different question: how fast is the error budget
being spent? A burn rate of 1 uses exactly the month's budget in a
month.

| Alert | Fires when the burn rate is above | In both windows | Budget spent by then | Goes to |
| --- | --- | --- | --- | --- |
| `ErrorBudgetBurnFast` | 14.4 (7.2% of requests failing) | 1 hour and 5 minutes | 2% | pager |
| | 6 (3%) | 6 hours and 30 minutes | 5% | pager |
| `ErrorBudgetBurnSlow` | 3 (1.5%) | 1 day and 2 hours | 10% | ticket |
| | 1 (0.5%) | 3 days and 6 hours | 10% | ticket |
| `GradingBudgetBurn` | 6 (30% of answers not graded immediately) | 6 hours and 30 minutes | 5% | ticket |

Each rule needs two windows to agree. The long one keeps a two-minute
blip from paging anyone. The short one makes the alert stop soon after
the problem does, instead of staying red for an hour while the long
window drains.

A grader that is completely down is paged by `GraderOffline` after five
minutes, so `GradingBudgetBurn` is only a ticket. It is there for the
grader that is nominally up but refusing or failing a large share of
answers.

### Low traffic

Ratios mislead on a quiet site. At three in the morning one failed
request out of three is a 33% error rate, and it is not an incident.
Every burn-rate alert therefore also requires a minimum number of
failures in its long window (more than 10 for the site, more than 5 for
grading) before it can fire. A full outage on a quiet night is still
caught by `AppDown`, which does not depend on traffic.

## Where they run

In production, Prometheus and Alertmanager run on the server itself
([`install.sh`](../ops/observability/production/install.sh)), bound to
the loopback address. A firing alert is pushed to a phone through ntfy:
pages at the highest priority and repeated hourly, tickets at normal
priority. The topic name is a random secret kept on the server.

One thing this cannot do is report its own death: if the server is
gone, so is the thing that would have said so. That case is what the
outside probe is for.

## Tested

`promtool test rules` runs in CI against invented histories:

- a full outage pages within six minutes, and not within three;
- two bad minutes during a restart page nobody and open no ticket;
- a steady 2% error rate opens a ticket and does not page;
- one failure among three requests does nothing;
- failed grades do not spend the site's budget;
- a grader failing half its answers opens a ticket.

## When the budget is spent

If a month's availability budget is gone, the next change to the site
is the one that stops it happening again, ahead of any feature. That
rule costs nothing to write down on a one-person project, and it is the
point of having a budget at all.
