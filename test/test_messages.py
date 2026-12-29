"""The messages between an orchestrator and its agents."""

from dataclasses import FrozenInstanceError
import multiprocessing
import pickle
from typing import get_args, get_type_hints

import pytest

from PyOrchestrate.core.agent import BaseProcessAgent
from PyOrchestrate.core.capabilities.errors import (
    CapabilityError,
    ServiceError,
    received_error,
    sent_error,
)
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentReady,
    AgentStarted,
    CallError,
    CapabilityCall,
    CapabilityResult,
    Heartbeat,
    Progress,
    ServiceReply,
    ServiceRequest,
    StateField,
    StateReport,
)

ERROR = CallError(422, "Only 2 left", "out_of_stock", {"left": 2}, True)
MESSAGES = [
    AgentStarted(),
    AgentReady(),
    AgentClosing(),
    Heartbeat(),
    Progress(40),
    StateReport((StateField("pending", {"type": "integer"}, None),), {"pending": 1}, 2),
    ServiceRequest("r1", "reports", "generate", '{"title": "x"}', 5.0),
    CapabilityResult("r1", ["any", {"value": None}]),
    CapabilityResult("r1", error=ERROR, stopping=True),
    CapabilityResult("r1", expired=True),
    CapabilityCall("r1", "generate", {"title": "x"}, 5.0),
    ServiceReply("r1", 1.5),
    ServiceReply("r1", error=ERROR),
]
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]


def send_back(end) -> None:
    for _ in MESSAGES:
        end.send(end.recv())


@pytest.mark.parametrize("method", METHODS)
def test_a_message_is_the_same_on_the_other_side(method):
    context = multiprocessing.get_context(method)
    ours, theirs = context.Pipe()
    process = context.Process(target=send_back, args=(theirs,))
    process.start()

    for message in MESSAGES:
        ours.send(message)
        assert ours.poll(20)
        received = ours.recv()
        assert type(received) is type(message)
        assert received == message

    process.join(10)
    assert process.exitcode == 0


@pytest.mark.parametrize("message", MESSAGES, ids=lambda item: type(item).__name__)
def test_a_message_cannot_be_changed(message):
    with pytest.raises(FrozenInstanceError):
        message.request_id = "another"


def test_what_an_agent_may_send_can_be_read_from_its_annotation():
    kinds = get_args(get_type_hints(BaseProcessAgent.send_message)["msg"])

    assert {Heartbeat, StateReport} < set(kinds)


def test_a_message_is_small():
    result = CapabilityResult("0123456789abcdef" * 2, "a" * 100)

    assert len(pickle.dumps(result)) < 275


def test_an_expected_error_is_the_same_on_the_other_side():
    class OutOfStock(ServiceError):
        reason = "out_of_stock"

    error = received_error(sent_error(OutOfStock("Only 2 left", data={"left": 2})))

    assert type(error) is ServiceError  # The caller may not have the subclass.
    assert (str(error), error.code) == ("Only 2 left", 422)
    assert (error.reason, error.data) == ("out_of_stock", {"left": 2})
    assert not error.interrupted


def test_another_error_is_the_same_on_the_other_side():
    error = received_error(CallError(503, "Stopping", interrupted=True))

    assert type(error) is CapabilityError
    assert (str(error), error.code, error.interrupted) == ("Stopping", 503, True)
    assert (error.reason, error.data) == (None, None)
