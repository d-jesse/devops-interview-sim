"""Which commit is running, so a deploy can prove the new code is live
rather than only that something answered the health check."""

import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def _read_git_head(root: Path) -> str | None:
    # Read .git directly: the service has no need for a git binary, and
    # the container image does not ship one.
    try:
        head = (root / ".git" / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        ref_file = root / ".git" / ref
        if ref_file.exists():
            return ref_file.read_text().strip()
        for line in (root / ".git" / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split(" ")[0]
    except OSError:
        pass
    return None


def current_version() -> str:
    """APP_VERSION if set (the container build sets it), else the checked
    out commit, else "unknown"."""
    return os.environ.get("APP_VERSION") or _read_git_head(_ROOT) or "unknown"


VERSION = current_version()
