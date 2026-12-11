# 6. Plain HTML and JavaScript, with a hashed content security policy

## Context

The interface is a handful of pages. A framework and a bundler would add a
dependency tree, a build stage and a supply chain to something a
reviewer can otherwise read in a browser's "view source".

Without a build step the scripts are inline, and the usual way to allow
inline scripts in a content security policy is `'unsafe-inline'`, which
gives up most of the policy's protection.

## Decision

Keep the pages as static HTML with inline scripts and no build step. At
startup the server computes a SHA-256 hash of every inline script and
sends a policy that allows exactly those scripts and nothing else.

## Consequences

- No `node_modules`, and no JavaScript dependencies to audit or update.
- An injected script does not run, because its hash is not on the list.
  This matters here: the pages display text written by candidates and
  by a language model.
- Editing a script changes its hash automatically; there is nothing to
  remember.
- Shared code is copied between pages instead of imported. At this
  size that is tolerable; at three times the size it would not be.
- Browser tests fail on any console error or blocked script, so a
  policy that is too strict is caught before release.
