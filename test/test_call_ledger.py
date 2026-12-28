"""The ledger of the calls between agents."""

import pytest

from PyOrchestrate.core.capabilities import CapabilityError, ServiceError
from PyOrchestrate.core.orchestrator.call_ledger import (
    Caller,
    CallLedger,
    Calls,
    Connection,
    Expected,
    Failed,
    Refusals,
    client_name,
)

COLLECTOR = Caller("workload", "collector")
PUBLISHER = Caller("workload", "publisher")
SAVE = Connection(COLLECTOR, "store", "publisher", "save")
LATEST = Connection(COLLECTOR, "sensors", "sensor", "latest")


@pytest.fixture
def ledger() -> CallLedger:
    return CallLedger()


def test_counts_each_connection_apart(ledger):
    ledger.sent(SAVE, 1.0)
    ledger.sent(SAVE, 3.0)
    ledger.sent(LATEST, 2.0)

    assert ledger.calls() == {SAVE: Calls(2, 3.0), LATEST: Calls(1, 2.0)}


class OutOfStock(ServiceError):
    reason = "out_of_stock"


def test_keeps_the_last_expected_error_and_the_last_failure(ledger):
    ledger.sent(SAVE, 1.0)
    ledger.ended(SAVE, OutOfStock("two left", data={"left": 2}), 2.0)
    ledger.ended(SAVE, OutOfStock("one left"), 3.0)
    ledger.ended(SAVE, CapabilityError("RuntimeError: no", 500), 4.0)
    ledger.sent(SAVE, 5.0)

    expected = Expected(2, 3.0, "out_of_stock", "one left")
    failed = Failed(1, 4.0, "RuntimeError: no")
    assert ledger.calls() == {SAVE: Calls(2, 5.0, expected, failed)}


def test_a_long_message_is_cut(ledger):
    ledger.sent(SAVE, 1.0)
    ledger.ended(SAVE, ServiceError("x" * 201), 2.0)
    ledger.ended(SAVE, CapabilityError("y" * 200, 500), 2.0)

    calls = ledger.calls()[SAVE]
    assert calls.expected.message == "x" * 199 + "…"
    assert calls.failed.message == "y" * 200


def test_an_interrupted_call_is_in_neither_count(ledger):
    error = CapabilityError("agent terminated during the call", 502)
    error.interrupted = True
    ledger.sent(SAVE, 1.0)
    ledger.ended(SAVE, error, 2.0)

    assert ledger.calls() == {SAVE: Calls(1, 1.0)}


def test_an_outcome_does_not_bring_a_connection_back(ledger, monkeypatch):
    monkeypatch.setattr(CallLedger, "MAX_CONNECTIONS", 2)
    third = Connection(COLLECTOR, "store", "publisher", "third")
    ledger.sent(SAVE, 1.0)
    ledger.sent(LATEST, 2.0)
    # The end of a call does not make its connection a recent one.
    ledger.ended(SAVE, CapabilityError("no", 500), 3.0)
    ledger.sent(third, 4.0)
    ledger.ended(SAVE, CapabilityError("no", 500), 5.0)

    assert set(ledger.calls()) == {LATEST, third}


def test_a_refusal_keeps_the_last_code(ledger):
    ledger.refused(COLLECTOR, "store", 404, 1.0)
    ledger.refused(COLLECTOR, "store", 409, 2.0)

    assert ledger.refusals() == {(COLLECTOR, "store"): Refusals(2, 2.0, 409)}


def test_made_up_names_push_out_the_oldest(ledger):
    for number in range(20):
        ledger.refused(COLLECTOR, f"s{number}", 404, float(number))
    ledger.refused(PUBLISHER, "store", 404, 0.0)

    kept = {service for caller, service in ledger.refusals() if caller == COLLECTOR}
    assert kept == {f"s{number}" for number in range(4, 20)}
    assert (PUBLISHER, "store") in ledger.refusals()


def test_the_least_recent_connection_goes_first(ledger, monkeypatch):
    monkeypatch.setattr(CallLedger, "MAX_CONNECTIONS", 3)
    first, second, third, fourth = (
        Connection(COLLECTOR, "store", "publisher", name) for name in "abcd"
    )
    for now, connection in enumerate((first, second, third, first, fourth)):
        ledger.sent(connection, float(now))

    assert set(ledger.calls()) == {first, third, fourth}


def test_the_least_recent_refused_caller_goes_first(ledger, monkeypatch):
    monkeypatch.setattr(CallLedger, "MAX_CONNECTIONS", 2)
    names = ("a", "b", "a", "c")
    for now, name in enumerate(names):
        ledger.refused(Caller("workload", name), "store", 404, float(now))

    assert {caller.name for caller, _ in ledger.refusals()} == {"a", "c"}


def test_answers_are_copies(ledger):
    ledger.sent(SAVE, 1.0)
    ledger.refused(COLLECTOR, "store", 404, 1.0)
    ledger.calls().clear()
    ledger.refusals().clear()

    assert ledger.calls() and ledger.refusals()


@pytest.mark.parametrize(
    "sender, name",
    [
        ("cli", "cli"),
        ("web_interface", "web_interface"),
        ("mcp_server", "mcp_server"),
        ("x", "other"),
        ("", "other"),
    ],
)
def test_unknown_senders_share_a_name(sender, name):
    assert client_name(sender) == name
