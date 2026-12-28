"""Response security headers, including a Content-Security-Policy that
allows only the scripts this app ships.

The pages keep their JavaScript inline, so instead of the usual escape
hatch ('unsafe-inline', which would let any injected <script> run) the
policy lists the SHA-256 of each inline script. A script that is not
byte-for-byte one of ours does not execute.
"""

import base64
import hashlib
import re
from pathlib import Path

_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", re.DOTALL | re.IGNORECASE)


def inline_script_hashes(html: str) -> list[str]:
    hashes = []
    for attrs, body in _INLINE_SCRIPT.findall(html):
        # Data blocks such as JSON-LD are never executed, so need no entry.
        if "application/ld+json" in attrs:
            continue
        digest = hashlib.sha256(body.encode("utf-8")).digest()
        hashes.append(f"'sha256-{base64.b64encode(digest).decode()}'")
    return hashes


def hashes_for(*paths: Path) -> list[str]:
    found: list[str] = []
    for path in paths:
        for value in inline_script_hashes(path.read_text(encoding="utf-8")):
            if value not in found:
                found.append(value)
    return found


def content_security_policy(script_hashes: list[str]) -> str:
    return "; ".join(
        [
            "default-src 'none'",
            "script-src " + " ".join(script_hashes or ["'none'"]),
            # Inline style attributes are used throughout the markup. A
            # stylesheet cannot run code, so this is the accepted trade.
            "style-src 'self' 'unsafe-inline'",
            # The landing page's technology icons come from jsDelivr.
            "img-src 'self' data: https://cdn.jsdelivr.net",
            "connect-src 'self'",
            "manifest-src 'self'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )


# For responses that are not pages (JSON, redirects, static assets):
# nothing may be loaded by them and they may not be framed.
API_CSP = "default-src 'none'; frame-ancestors 'none'"

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # The microphone is allowed for this site only, for the dictate button
    # on the interview page. Nothing else is.
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

HSTS = "max-age=31536000"
