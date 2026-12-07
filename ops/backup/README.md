# Backups and restore

The only state worth backing up is the SQLite database
(`data/app.db`: accounts, sessions, interview history). The question
bank has its own source of truth off the server, and everything else is
rebuilt from this repository.

There are two layers, because they fail differently.

| Layer | Protects against | Does not protect against | Loses at most |
| --- | --- | --- | --- |
| Daily on-box snapshot (`snapshot.py`) | bad deploy, corrupted file, accidental delete | losing the server or its disk | 24 hours |
| Litestream to object storage (`litestream.yml`) | losing the server entirely | someone deleting the bucket | about a second |

## A backup is only real if it restores

`restore-drill.sh` proves the Litestream path end to end and runs in CI
on every push. It starts a throwaway S3-compatible store, replicates a
database to it using the production `litestream.yml` while the app's own
code is writing rows, deletes the database and Litestream's local state,
restores from the bucket alone, and compares every row. Run it yourself
with nothing but Docker:

```bash
ops/backup/restore-drill.sh
```

`tests/test_backup_snapshot.py` does the same for the snapshot script:
restore a snapshot and read the data back, retention, and that a failed
run never leaves a partial file or removes an older good snapshot.

## Restore from an on-box snapshot

```bash
ls -lt /var/backups/devops-interview-sim/            # pick one
sudo systemctl stop devops-interview-sim
cd /opt/devops-interview-sim/data
sudo -u deploy mv app.db app.db.broken               # keep the evidence
sudo rm -f app.db-wal app.db-shm
sudo -u deploy sh -c 'gunzip -c /var/backups/devops-interview-sim/app-<STAMP>.db.gz > app.db'
sudo -u deploy sqlite3 app.db 'PRAGMA integrity_check'   # or python3 -c with sqlite3
sudo systemctl start devops-interview-sim
```

## Restore from Litestream (new server, or the disk is gone)

```bash
sudo systemctl stop devops-interview-sim litestream
set -a; . /etc/litestream.env; set +a
export LITESTREAM_DB_PATH=/opt/devops-interview-sim/data/app.db
sudo -E -u deploy litestream restore -config /opt/devops-interview-sim/ops/backup/litestream.yml "$LITESTREAM_DB_PATH"
sudo systemctl start litestream devops-interview-sim
```

Add `-timestamp 2026-01-31T12:00:00Z` to restore to a moment before
something went wrong, rather than to the latest state.

## Turning on Litestream

It needs a bucket and a key pair, which only the account owner can
create (any S3-compatible provider works: Hetzner Object Storage,
Backblaze B2, Cloudflare R2, AWS S3). Scope the key to that one bucket.

1. Create a private bucket and an access key limited to it.
2. On the server, as root, write `/etc/litestream.env` with mode `0600`:

   ```
   LITESTREAM_BUCKET=<bucket name>
   LITESTREAM_ENDPOINT=https://<provider endpoint>
   LITESTREAM_REGION=<region>
   LITESTREAM_ACCESS_KEY_ID=<key id>
   LITESTREAM_SECRET_ACCESS_KEY=<secret>
   ```

3. Run the playbook with `-e litestream_enabled=true`
   (see [`ansible/`](../../ansible/)), which installs Litestream and the
   `litestream.service` unit from this directory.
4. Confirm it is replicating: `journalctl -u litestream -n 20`, then run
   the restore command above with `-o /tmp/restore-test.db` and check it
   opens.

## Status on the live server

The daily snapshot timer is installed and running. Litestream is not
enabled yet: it is waiting on a bucket and credentials.
