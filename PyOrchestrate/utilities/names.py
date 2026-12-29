"""How the long name of a replica is shown to people."""

import re

# What a replica has after the name of its workload: 32 digits, of which the last eight
# are kept, as in the web console.
_MIDDLE = re.compile(r"[0-9a-f]{24}(?=[0-9a-f]{8}$)")


def short_agent(name: str) -> str:
    """Return the name of a replica without the middle of its long identifier."""
    return _MIDDLE.sub("…", name)
