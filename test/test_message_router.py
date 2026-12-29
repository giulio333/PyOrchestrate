"""What becomes of the messages of the agents, by their class and their attempt."""

from collections.abc import Iterator
from threading import Barrier, Thread
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.agent.state_reports import StateReport
from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentReady,
    AgentStarted,
    CapabilityResult,
    Heartbeat,
    Progress,
    ServiceReply,
    ServiceRequest,
)
from PyOrchestrate.core.orchestrator.event_bus import OrchestratorEventBus
from PyOrchestrate.core.orchestrator.event_store import EventStore
from PyOrchestrate.core.orchestrator.message_router import MessageRouter
from PyOrchestrate.core.utilities.agent_line import AgentHub
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

KEY = AttemptKey(uuid4(), 1)
STATE = StateReport((), {}, 0.0)
REQUEST = ServiceRequest("r1", "reports", "generate", "{}", 5.0)


class Heard:
    """A router with what it tells to the rest of the orchestrator."""

    def __init__(self, router: MessageRouter, bus: OrchestratorEventBus):
        self.router = router
        self.bus = bus
        self.told: list[tuple] = []
        router.on_readiness = lambda key, ready: self.told.append((key, ready))
        router.on_progress = lambda key, percent: self.told.append((key, percent))
        router.on_state = lambda key, report: self.told.append((key, report))

    def events(self) -> list[tuple[str, str | None]]:
        return [(event.event_name, event.agent) for event in self.bus.get_history()]


@pytest.fixture
def logger() -> MagicMock:
    return MagicMock()


@pytest.fixture
def heard(logger) -> Iterator[Heard]:
    bus = OrchestratorEventBus(EventStore())
    hub = AgentHub()
    heard = Heard(MessageRouter(bus, hub, logger), bus)
    heard.router.activate_generation("agent", KEY)
    yield heard
    heard.router.stop()
    hub.close()
    bus.shutdown()


@pytest.mark.parametrize(
    "message, event",
    [
        (AgentStarted(), OrchestratorEvent.AGENT_STARTED),
        (AgentReady(), OrchestratorEvent.AGENT_READY),
        (Heartbeat(), OrchestratorEvent.AGENT_HEARTBEAT),
    ],
)
def test_message_is_published_with_the_name_of_its_agent(heard, message, event):
    heard.router.route_agent_message((KEY, message))

    assert heard.events() == [(event.value, "agent")]


def test_what_is_not_an_event_stays_out_of_the_history(heard):
    for message in (Progress(40), STATE, AgentReady(), AgentClosing()):
        heard.router.route_agent_message((KEY, message))

    assert heard.told == [(KEY, 40), (KEY, STATE), (KEY, True), (KEY, False)]
    # An agent that says it is closing has not ended yet.
    assert heard.events() == [(OrchestratorEvent.AGENT_READY.value, "agent")]


def test_calls_go_to_the_broker(heard):
    broker = heard.router.capability_broker = MagicMock()
    answer = CapabilityResult("r1", "done")

    for message in (REQUEST, answer, AgentClosing()):
        heard.router.route_agent_message((KEY, message))

    broker.route_service.assert_called_once_with("agent", KEY, REQUEST)
    broker.resolve.assert_called_once_with(KEY, answer)
    broker.agent_stopping.assert_called_once_with("agent", KEY)
    assert heard.events() == []


def test_readiness_the_broker_refuses_is_not_published(heard):
    heard.router.capability_broker = MagicMock()
    heard.router.capability_broker.agent_ready.return_value = False

    heard.router.route_agent_message((KEY, AgentReady()))

    assert (heard.told, heard.events()) == ([], [])


@pytest.mark.parametrize(
    "message",
    [
        "text",
        None,
        {"event": "agent_heartbeat"},
        ServiceReply("r1"),  # Of the orchestrator, not of an agent.
        ServiceMessage.create_command("agent", "stop"),
    ],
    ids=lambda message: type(message).__name__,
)
def test_message_of_another_class_is_logged_and_ignored(heard, logger, message):
    heard.router.capability_broker = MagicMock()

    heard.router.route_agent_message((KEY, message))

    assert (heard.told, heard.events()) == ([], [])
    assert heard.router.capability_broker.mock_calls == []
    (warning,) = logger.warning.call_args.args
    assert type(message).__name__ in warning and "'agent'" in warning


@pytest.mark.parametrize("over", ["replaced", "terminated", "retired", "unknown"])
def test_only_the_active_attempt_of_an_agent_is_heard(heard, over):
    old, new = KEY, AttemptKey(KEY.instance_id, 2)
    if over == "replaced":
        heard.router.activate_generation("agent", new)
    elif over == "terminated":
        heard.router.notify_agent_terminated("agent", old, {})
    elif over == "retired":
        assert heard.router.retire_generation(old)
    else:
        old = AttemptKey(uuid4(), 1)
    before = heard.events()
    heard.router.capability_broker = MagicMock()

    for message in (AgentReady(), Heartbeat(), Progress(1), STATE, REQUEST, "text"):
        heard.router.route_agent_message((old, message))

    assert (heard.told, heard.events()) == ([], before)
    assert heard.router.capability_broker.mock_calls == []
    heard.router.activate_generation("agent", new)
    heard.router.route_agent_message((new, Progress(1)))
    assert heard.told == [(new, 1)]


def test_the_attempts_that_are_over_leave_nothing_behind(heard):
    for generation in range(1, 1001):
        heard.router.activate_generation(
            "agent", AttemptKey(KEY.instance_id, generation)
        )
    assert len(heard.router._active) == 1

    assert heard.router.retire_generation(AttemptKey(KEY.instance_id, 1000))
    assert not heard.router._active


def test_attempt_ends_once_whoever_says_it(heard):
    broker = heard.router.capability_broker = MagicMock()
    together = Barrier(8)

    def end() -> None:
        together.wait(5)
        heard.router.notify_agent_terminated("agent", KEY, {"outcome": "succeeded"})

    threads = [Thread(target=end) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    (event,) = heard.bus.get_history()
    assert event.event_name == OrchestratorEvent.AGENT_TERMINATED.value
    assert event.data["outcome"] == "succeeded"
    broker.agent_terminated.assert_called_once_with("agent", KEY)


def test_start_and_stop_can_be_repeated(heard):
    router = heard.router
    assert not router.is_running()
    router.stop()

    router.start()
    router.start()
    assert router.is_running()

    router.stop()
    assert not router.is_running()


class OfTheUser:
    """What a user may pass to `send_message`, against its annotation."""


class SaysAnything:
    def execute(self):
        super().execute()
        for message in (OfTheUser(), None, "text", 5, ServiceReply("r1"), Heartbeat()):
            self.send_message(message)
        self.report_progress(80)


class ProcessSaysAnything(SaysAnything, BaseProcessAgent):
    pass


class ThreadSaysAnything(SaysAnything, BaseThreadAgent):
    pass


@pytest.mark.parametrize("agent", [ProcessSaysAnything, ThreadSaysAnything])
def test_router_goes_on_after_what_it_does_not_know(agent):
    warnings: list[str] = []
    with running_engine() as engine:
        engine.logger.add(lambda line: warnings.append(str(line)), level="WARNING")
        engine.apply(JobSpec("job", AgentTemplate(agent)))
        wait_for(lambda: engine.workload("job").result is not None)

        assert engine.workload("job").result is OutcomeKind.SUCCEEDED
        assert engine.workload("job").progress == 80
        name = OrchestratorEvent.AGENT_HEARTBEAT.value
        assert len(engine.event_bus.get_history(event_type=name)) == 1

    ignored = [line for line in warnings if "Ignoring a message" in line]
    kinds = ["OfTheUser", "NoneType", "str", "int", "ServiceReply"]
    assert len(ignored) == len(kinds)
    assert all(kind in line for kind, line in zip(kinds, ignored))
