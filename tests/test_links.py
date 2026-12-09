"""Every link between the site's own pages goes somewhere."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "static").glob("*.html")) + sorted((ROOT / "private").glob("*.html"))
INTERNAL_LINK = re.compile(r"""(?:href|src)=["'](/[^"'#?$]*)""")


def _internal_links():
    for page in PAGES:
        for target in sorted(set(INTERNAL_LINK.findall(page.read_text()))):
            yield pytest.param(target, id=f"{page.name} -> {target}")


@pytest.mark.parametrize("target", _internal_links())
def test_internal_link_resolves(admin_client, target):
    # As the admin, so that the one link to the admin page counts too.
    resp = admin_client.get(target, follow_redirects=True)
    # A link to an API route that needs a POST or a session still proves
    # the route exists if it answers with anything but "not found".
    assert resp.status_code != 404, f"{target} is linked from a page but does not exist"
