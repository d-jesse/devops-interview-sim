"""Helper for restore-drill.sh. Writes and fingerprints data through the
app's own schema and functions, so the drill exercises the real
database rather than a stand-in table.

    drill_data.py seed          create the schema plus a first batch of rows
    drill_data.py more          write a second batch (while replication is live)
    drill_data.py fingerprint   print a hash of every row that must survive
"""

import hashlib
import json
import sys

from app.attempts import save_attempt
from app.db import get_connection, init_db
from app.users import create_user


def write_batch(label: str, count: int) -> None:
    for i in range(count):
        user = create_user(f"{label}-{i}@drill.test", f"{label} {i}", password_hash="not-a-real-hash")
        save_attempt(
            user["id"], 5, "drill-model", "live", 7.5,
            [{"category": "Drill", "prompt": f"{label} question {i}", "score": 7, "verdict": "ok"}],
        )


def fingerprint() -> str:
    conn = get_connection()
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            sys.exit(f"integrity_check failed: {check}")
        rows = {
            table: [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("users", "attempts")
        }
    finally:
        conn.close()
    counts = {table: len(found) for table, found in rows.items()}
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return f"{digest} {json.dumps(counts, sort_keys=True)}"


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "seed":
        init_db()
        write_batch("before", 20)
    elif command == "more":
        write_batch("during", 20)
    elif command == "fingerprint":
        print(fingerprint())
    else:
        sys.exit(__doc__)
