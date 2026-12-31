"""How the names and the texts of the agents are shown to people."""

import re

# What a replica has after the name of its workload: 32 digits, of which the last eight
# are kept, as in the web console.
_MIDDLE = re.compile(r"[0-9a-f]{24}(?=[0-9a-f]{8}$)")

# All but the tab and the new line. A lone escape character is enough to disarm a
# sequence: what is left of it is plain text.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def without_controls(text: str) -> str:
    """Return a text without the characters that could act on the terminal."""
    return _CONTROL.sub("", text)


def short_agent(name: str) -> str:
    """Return the name of a replica without the middle of its long identifier."""
    return _MIDDLE.sub("…", name)
