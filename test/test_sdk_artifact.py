"""The Sphinx artifact in the repository can be turned into pages by Mintlify."""

import json
import re
from pathlib import Path

ARTIFACT = Path(__file__).parent.parent / "docs" / "sdk-artifacts" / "sphinx-output"

# `<em> | </em>`: the space belongs outside the tag, see sphinx/conf.py
SPACE_IN_EMPHASIS = re.compile(r"<(em|strong)>(?:\s[^<]*|[^<]*\s)</\1>")


def test_no_emphasis_starts_or_ends_with_a_space():
    pages = {
        path.name: json.loads(path.read_text(encoding="utf-8")).get("body", "")
        for path in ARTIFACT.glob("*.fjson")
    }
    assert any(pages.values()), f"no page in {ARTIFACT}"

    found = {
        name: count
        for name, body in pages.items()
        if (count := sum(1 for _ in SPACE_IN_EMPHASIS.finditer(body)))
    }
    assert not found, (
        "Mintlify doubles a page for each of these, until the deploy fails with "
        f"'Invalid string length': {found}"
    )
