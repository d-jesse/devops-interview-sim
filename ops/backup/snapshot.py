#!/usr/bin/env python3
"""Take a consistent, compressed snapshot of the SQLite database and
keep the newest N.

    snapshot.py <database> <destination-dir> <keep>

Standard library only, so it runs with the system python3 and does not
depend on the app's virtualenv being healthy. Uses SQLite's online
backup API rather than copying the file: a plain copy taken mid-write
can be torn, especially with write-ahead logging on.

This is the on-box safety net (bad deploy, corrupted file, accidental
delete). It does not survive losing the server; Litestream replication
to object storage (litestream.yml) covers that.
"""

import gzip
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path


def snapshot(database: Path, dest_dir: Path, keep: int) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    raw = dest_dir / f".app-{stamp}.db.partial"
    final = dest_dir / f"app-{stamp}.db.gz"

    try:
        with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(raw)) as copy:
            source.backup(copy)
            # A snapshot that cannot be read back is worse than none:
            # check it before it is allowed to replace an older good one.
            check = copy.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"snapshot failed integrity_check: {check}")
        with open(raw, "rb") as src, gzip.open(final, "wb") as dst:
            shutil.copyfileobj(src, dst)
    finally:
        raw.unlink(missing_ok=True)

    for old in sorted(dest_dir.glob("app-*.db.gz"))[:-keep]:
        old.unlink()
    return final


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    path = snapshot(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    print(f"wrote {path} ({path.stat().st_size} bytes)")
