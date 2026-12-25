"""Remember who called whom, in memory and for as long as the orchestrator runs."""

from dataclasses import dataclass
from typing import NamedTuple

_CLIENTS = ("cli", "web_interface", "mcp_server")


class Caller(NamedTuple):
    """Who makes a call."""

    kind: str
    """``workload``, ``route``, or ``client`` for one of the command interface."""
    name: str


class Connection(NamedTuple):
    """A caller, and what it calls."""

    caller: Caller
    service: str | None
    """None when the agent is called directly, without a Service."""
    workload: str
    """The workload that answers."""
    capability: str


@dataclass(frozen=True)
class Calls:
    """The calls of a connection that left for a replica."""

    count: int
    last: float
    """When the last one left, as ``time.time()``."""


@dataclass(frozen=True)
class Refusals:
    """The calls of a caller to a Service that never left for a replica."""

    count: int
    last: float
    """When the last one was refused, as ``time.time()``."""
    code: int
    """The code of the last one."""


def client_name(sender: str) -> str:
    """Return the name a client of the command interface is shown with.

    The sender is whatever the client says it is, so unknown ones share a name.
    """
    return sender if sender in _CLIENTS else "other"


class CallLedger:
    """Count the calls and the refusals.

    It has no lock: `CapabilityBroker` uses it under its own. The callers choose the
    names of what they call, so what it holds is limited, and the least recent goes.
    """

    MAX_CONNECTIONS = 1000
    """Connections kept, and callers whose refusals are kept."""
    MAX_REFUSED = 16
    """Services kept among the refusals of a caller."""

    def __init__(self) -> None:
        """Create an empty ledger."""
        # The most recent last, as every write puts its entry there.
        self._calls: dict[Connection, Calls] = {}
        self._refusals: dict[Caller, dict[str, Refusals]] = {}

    def sent(self, connection: Connection, now: float) -> None:
        """Count a call that leaves for a replica."""
        known = self._calls.pop(connection, None)
        self._calls[connection] = Calls(known.count + 1 if known else 1, now)
        _limit(self._calls, self.MAX_CONNECTIONS)

    def refused(self, caller: Caller, service: str, code: int, now: float) -> None:
        """Count a call that does not reach a replica."""
        services = self._refusals.pop(caller, {})
        known = services.pop(service, None)
        services[service] = Refusals(known.count + 1 if known else 1, now, code)
        self._refusals[caller] = services
        _limit(services, self.MAX_REFUSED)
        _limit(self._refusals, self.MAX_CONNECTIONS)

    def calls(self) -> dict[Connection, Calls]:
        """Return a copy of the calls."""
        return dict(self._calls)

    def refusals(self) -> dict[tuple[Caller, str], Refusals]:
        """Return a copy of the refusals, by caller and Service."""
        return {
            (caller, service): refusals
            for caller, services in self._refusals.items()
            for service, refusals in services.items()
        }


def _limit(entries: dict, most: int) -> None:
    """Drop the first entry when there are too many."""
    if len(entries) > most:
        del entries[next(iter(entries))]
