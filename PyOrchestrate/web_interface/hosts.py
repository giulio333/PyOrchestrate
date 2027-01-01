"""Which names the web interface answers to.

Any site can point a name of its own at this machine. To the browser its pages are
then of the same origin as the console, and no check on the origin stops them, but the
requests still carry that name in ``Host``. Nobody can point an address elsewhere, so a
request to an address is always accepted.
"""

from collections.abc import Callable, Iterable
from ipaddress import ip_address
import re

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint

# With the underscore, which the names of containers may have.
_NAME = r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*"
_HOST = re.compile(rf"(?:\[([0-9a-f:.]+)\]|({_NAME})\.?)(?::[0-9]*)?")
_REFUSED = (
    "This server does not know itself as {name}. If that is its name, start it with "
    "--allowed-host {name}"
)
_UNREADABLE = "A request needs one Host header, with a name or an address"


def check_name(name: str) -> str:
    """Return a host name in the form ``refuse_other_hosts`` compares.

    Raises:
        ValueError: If it is not a name alone: a port, a scheme and a wildcard are refused.
    """
    lowered = name.lower()
    if not re.fullmatch(_NAME, lowered):
        raise ValueError(
            f"{name!r} is not a host name: write it alone, as in console.example.com"
        )
    return lowered


def _asked_host(request: Request) -> str | None:
    """Return the name or the address of a request, without the port."""
    hosts = request.headers.getlist("host")
    found = _HOST.fullmatch(hosts[0].lower()) if len(hosts) == 1 else None
    return (found[1] or found[2]) if found else None


def _is_address(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


def refuse_other_hosts(names: Iterable[str]) -> Callable:
    """Build the middleware that answers only to some names, and to every address."""
    known = frozenset(names)

    async def check(request: Request, call_next: RequestResponseEndpoint) -> Response:
        host = _asked_host(request)
        if host is not None and (host in known or _is_address(host)):
            return await call_next(request)
        detail = _REFUSED.format(name=host) if host else _UNREADABLE
        return JSONResponse({"detail": detail}, status_code=400)

    return check
