import gzip
import importlib.util
import sqlite3
from pathlib import Path

from app.config import settings
from app.users import create_user

_spec = importlib.util.spec_from_file_location(
    "snapshot", Path(__file__).parent.parent / "ops" / "backup" / "snapshot.py"
)
snapshot_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snapshot_module)


def _restore(snapshot_path: Path, to: Path) -> sqlite3.Connection:
    to.write_bytes(gzip.decompress(snapshot_path.read_bytes()))
    return sqlite3.connect(to)


def test_snapshot_can_be_restored_with_its_data(tmp_path):
    create_user("kept@example.com", "Kept", password_hash="x")
    path = snapshot_module.snapshot(settings.db_path, tmp_path / "backups", keep=14)

    conn = _restore(path, tmp_path / "restored.db")
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    emails = {row[0] for row in conn.execute("SELECT email FROM users")}
    assert "kept@example.com" in emails
    conn.close()


def test_snapshot_keeps_only_the_newest_n(tmp_path, monkeypatch):
    dest = tmp_path / "backups"
    stamps = iter(f"2026010{i}T000000Z" for i in range(1, 6))
    monkeypatch.setattr(snapshot_module.time, "strftime", lambda *args: next(stamps))
    for _ in range(5):
        snapshot_module.snapshot(settings.db_path, dest, keep=3)
    assert sorted(p.name for p in dest.iterdir()) == [
        "app-20260103T000000Z.db.gz",
        "app-20260104T000000Z.db.gz",
        "app-20260105T000000Z.db.gz",
    ]


def test_failed_snapshot_leaves_no_partial_file_and_keeps_old_ones(tmp_path):
    dest = tmp_path / "backups"
    good = snapshot_module.snapshot(settings.db_path, dest, keep=3)
    not_a_database = tmp_path / "garbage.db"
    not_a_database.write_bytes(b"this is not sqlite" * 100)
    try:
        snapshot_module.snapshot(not_a_database, dest, keep=3)
        raise AssertionError("expected the snapshot to fail")
    except sqlite3.DatabaseError:
        pass
    assert [p.name for p in dest.iterdir()] == [good.name]
