"""Remember who called whom, in memory and for as long as the orchestrator runs."""

from dataclasses import dataclass, replace
from typing import NamedTuple

from PyOrchestrate.core.capabilities import CapabilityError

_CLIENTS = ("cli", "web_interface", "mcp_server")


class Caller(NamedTuple):
    """Who makes a call."""

    kind: str
    """``workload``, ``route``, or ``client`` for one of the command interface."""
    name: str


class Connection(NamedTuple):
    """A caller, and what it calls."""

    caller: Caller
    service: str
    workload: str
    """The workload that answers."""
    capability: str


@dataclass(frozen=True)
class Expected:
    """The calls that ended with an expected error."""

    count: int
    last: float
    """When the last one ended, as ``time.time()``."""
    reason: str
    """The one of the last."""
    message: str
    """The one of the last, cut to `CallLedger.MAX_MESSAGE`."""


@dataclass(frozen=True)
class Failed:
    """The calls that left for a replica and failed.

    A bug, a wrong result, the time run out or a replica that ended by itself.
    """

    count: int
    last: float
    """When the last one ended, as ``time.time()``."""
    message: str
    """The one of the last, cut to `CallLedger.MAX_MESSAGE`."""


@dataclass(frozen=True)
class Calls:
    """The calls of a connection that left for a replica."""

    count: int
    last: float
    """When the last one left, as ``time.time()``."""
    expected: Expected | None = None
    failed: Failed | None = None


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
    MAX_MESSAGE = 200
    """Characters kept of the message of an error."""

    def __init__(self) -> None:
        """Create an empty ledger."""
        # The most recent last, as every write puts its entry there.
        self._calls: dict[Connection, Calls] = {}
        self._refusals: dict[Caller, dict[str, Refusals]] = {}

    def sent(self, connection: Connection, now: float) -> None:
        """Count a call that leaves for a replica."""
        known = self._calls.pop(connection, None)
        self._calls[connection] = (
            replace(known, count=known.count + 1, last=now) if known else Calls(1, now)
        )
        _limit(self._calls, self.MAX_CONNECTIONS)

    def ended(self, connection: Connection, error: CapabilityError, now: float) -> None:
        """Count a call that left for a replica and ended with an error.

        One interrupted on purpose is not counted, or every rollout would look like
        a failure; nor is one of a connection that is not kept any more.
        """
        calls = self._calls.get(connection)
        if calls is None or error.interrupted:
            return
        message = _cut(str(error), self.MAX_MESSAGE)
        if error.reason is not None:
            count = calls.expected.count + 1 if calls.expected else 1
            calls = replace(calls, expected=Expected(count, now, error.reason, message))
        else:
            count = calls.failed.count + 1 if calls.failed else 1
            calls = replace(calls, failed=Failed(count, now, message))
        # In its place: only a new call makes a connection recent.
        self._calls[connection] = calls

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


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[: most - 1] + "…"


def _limit(entries: dict, most: int) -> None:
    """Drop the first entry when there are too many."""
    if len(entries) > most:
        del entries[next(iter(entries))]
