# 8. A person starts each deploy

## Context

Every push to `main` runs the tests, the linters, the image scan and
the infrastructure checks. The remaining question is whether a green
run should release itself.

The site has one server and no staging copy of the grader. A release
restarts the only process, and an interview in progress at that moment
waits a few seconds.

## Decision

Deployment is a separate workflow started by hand. It reruns the
checks, deploys over SSH, confirms that the live site reports the new
commit and is healthy, and puts the previous release back if it is not.

## Consequences

- Releases happen when someone is watching, and can be timed around
  use.
- The release itself is still automated and verified; only the decision
  to start it is manual.
- `main` can be ahead of production. The health endpoint reports the
  running commit so the difference is always visible.
- With a second server or a staging environment, releasing on merge
  with a canary would be the better choice, and this record should be
  replaced.
