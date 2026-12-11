# 5. SQLite on the application server

## Context

The site stores accounts, sessions, interviews in progress and saved
history. Traffic is small, and one process serves all of it.

## Decision

SQLite, in a file next to the application, in WAL mode.

## Consequences

- Nothing else to run, patch, secure or pay for, and no network hop
  between the application and its data.
- Backup is a file: a daily snapshot on the server through SQLite's
  online backup, with continuous replication to object storage
  available through Litestream. The restore is exercised in CI.
- The application cannot be spread over several servers while it
  writes to a local file. Given that the grader allows four answers a
  minute, the database is nowhere near being the limit; if that
  changes, moving to PostgreSQL is a contained change: the queries are plain
  SQL behind one connection helper.
- The server is a single point of failure, which the availability
  objective reflects.
