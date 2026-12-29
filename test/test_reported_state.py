"""An agent reports its state, over real orchestrators."""

from dataclasses import dataclass
import json
import os
import signal
from threading import Event
import time
from typing import Annotated, Any, Literal

import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ReportedState,
    ServiceSpec,
)
from PyOrchestrate.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    capability,
)
from PyOrchestrate.cli import OutputFormatter
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.utilities.command_handler import CommandPermissions
from PyOrchestrate.core.utilities.event import AgentEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from test.submitting import free_address, invoke
from test.test_agent_classes_command import refusal, send
from test.test_template_revisions import run_spawn_scenario
from test.test_workload_lifecycle import wait_for


@dataclass(frozen=True)
class QueueState:
    pending: Annotated[int, "Messages waiting in the queue"]
    phase: Literal["idle", "busy"] = "idle"


@dataclass(frozen=True)
class OtherState:
    pending: int
    errors: int


@pytest.fixture
def engine():
    orchestrator = Orchestrator(
        Orchestrator.Config(command_zmq_address=free_address(), min_ready_time=0.1)
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()


class ThreadServer(BaseThreadAgent):
    """Reports, then serves until it is stopped."""

    class Config(BaseThreadAgent.Config):
        state: Any = QueueState(3, "busy")

    config: Config

    def execute(self):
        super().execute()
        if self.config.state is not None:
            self.report_state(self.config.state)
        self.control_events.stop_event.wait(30)


class ProcessServer(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.report_state(QueueState(3, "busy"))
        self.control_events.stop_event.wait(30)


def deployment(replicas: int = 1, state: Any = QueueState(3, "busy")):
    template = AgentTemplate(ThreadServer, ThreadServer.Config(state=state))
    return DeploymentSpec("queue", template, replicas)


def states(engine: Orchestrator, count: int = 1) -> tuple[ReportedState, ...]:
    """Wait until that many replicas have reported."""
    wait_for(lambda: len(engine.reported_state()) == count)
    return engine.reported_state()


@pytest.mark.parametrize("agent", [ThreadServer, ProcessServer])
def test_the_state_of_a_running_agent_is_read(engine, agent):
    before = time.time()
    engine.apply(DeploymentSpec("queue", AgentTemplate(agent), 1))

    (state,) = states(engine)

    assert (state.workload, state.agent, state.attempt) == ("queue", "queue", 1)
    assert not state.ended
    assert before <= state.at <= time.time()
    assert dict(state.values) == {"pending": 3, "phase": "busy"}
    assert [field.name for field in state.fields] == ["pending", "phase"]
    assert state.fields[0].description == "Messages waiting in the queue"
    assert state.fields[1].schema == {"enum": ["idle", "busy"]}


def test_a_replica_that_reports_nothing_is_not_listed(engine):
    engine.apply(deployment(state=None))
    wait_for(lambda: engine.workload("queue").ready == 1)

    assert engine.reported_state("queue") == ()
    with pytest.raises(KeyError):
        engine.reported_state("other")


class Crashing(BaseProcessAgent):
    """Leaves a state in on_close() of its first attempt, and none in the second."""

    def execute(self):
        super().execute()
        if self.runtime.attempt > 1:
            self.control_events.stop_event.wait(30)
            return
        for number in range(200):
            self.report_state(QueueState(number))
        raise RuntimeError("disk full")

    def on_close(self):
        super().on_close()
        if self.runtime.attempt == 1:
            self.report_state(QueueState(1000))


@pytest.mark.parametrize("workload", ["deployment", "job"])
def test_a_crash_leaves_the_last_state_until_the_next_attempt(engine, workload):
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    template = AgentTemplate(Crashing)
    engine.apply(
        DeploymentSpec("queue", template, 1)
        if workload == "deployment"
        else JobSpec("queue", template, max_attempts=2)
    )
    wait_for(lambda: engine.workload("queue").next_retry_delay is not None)

    (state,) = engine.reported_state("queue")
    assert (state.attempt, state.ended, state.values["pending"]) == (1, True, 1000)

    now[0] += 10
    engine._controller.wake()
    wait_for(lambda: engine.workload("queue").ready == 1)
    assert engine.reported_state("queue") == ()


class Killed(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.report_state(QueueState(7))
        self.control_events.stop_event.wait(0.5)
        os.kill(os.getpid(), signal.SIGKILL)


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="it takes SIGKILL")
def test_a_killed_agent_leaves_the_last_state_it_sent(engine):
    engine.apply(JobSpec("queue", AgentTemplate(Killed)))
    wait_for(lambda: engine.workload("queue").result is not None)

    (state,) = engine.reported_state()
    assert (state.ended, state.values["pending"]) == (True, 7)


class SaysALot:
    """Sends more than a line holds, until it is stopped or has said it all."""

    messages = 2000

    def execute(self):
        super().execute()  # type: ignore[misc]
        self.report_state(QueueState(self.messages))  # type: ignore[attr-defined]
        for _ in range(self.messages):
            message = ServiceMessage.create_status(
                self.name,  # type: ignore[attr-defined]
                "success",
                AgentEvent.AGENT_HEARTBEAT.value,
            )
            message.payload["padding"] = "x" * 500
            self.send_message(message)  # type: ignore[attr-defined]

    def on_close(self):
        super().on_close()  # type: ignore[misc]
        self.report_state(QueueState(0))  # type: ignore[attr-defined]


class ProcessSaysALot(SaysALot, BaseProcessAgent):
    pass


class ThreadSaysALot(SaysALot, BaseThreadAgent):
    pass


class ProcessStopped(ProcessSaysALot):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)


class ThreadStopped(ThreadSaysALot):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)


@pytest.mark.parametrize("agent", [ProcessSaysALot, ThreadSaysALot])
def test_the_last_state_arrives_behind_many_messages(engine, agent):
    engine.apply(JobSpec("queue", AgentTemplate(agent)))
    wait_for(lambda: engine.workload("queue").result is not None)
    wait_for(lambda: not engine.memory.agents)

    assert engine.workload("queue").result is OutcomeKind.SUCCEEDED
    (state,) = engine.reported_state()
    assert (state.ended, state.values["pending"]) == (True, 0)


@pytest.mark.parametrize("agent", [ProcessStopped, ThreadStopped])
def test_a_stopped_agent_leaves_its_last_state(engine, agent):
    engine.apply(JobSpec("queue", AgentTemplate(agent)))
    states(engine)

    engine.cancel("queue")
    wait_for(lambda: engine.workload("queue").result is not None)
    wait_for(lambda: not engine.memory.agents)

    assert engine.workload("queue").result is OutcomeKind.CANCELLED
    (state,) = engine.reported_state()
    assert (state.ended, state.values["pending"]) == (True, 0)


def test_the_state_of_a_job_stays_until_it_runs_again(engine):
    release = Event()
    gate = [False]

    class Counting(BaseThreadAgent):
        def execute(self):
            super().execute()
            if gate[0]:
                assert release.wait(8)
            self.report_state(QueueState(5))

    engine.apply(JobSpec("count", AgentTemplate(Counting)))
    wait_for(lambda: engine.workload("count").result is not None)
    (first,) = engine.reported_state("count")
    assert (first.ended, first.values["pending"]) == (True, 5)

    # Whatever else changes.
    engine.apply(deployment())
    assert [state.workload for state in states(engine, 2)] == ["count", "queue"]

    gate[0] = True
    engine.run_job("count")
    wait_for(lambda: engine.workload("count").active == 1)
    assert engine.reported_state("count") == ()
    release.set()
    wait_for(lambda: engine.reported_state("count"))
    assert engine.reported_state("count")[0].at > first.at


def test_a_replica_that_is_removed_takes_its_state_away(engine):
    engine.apply(deployment(3))
    states(engine, 3)

    engine.scale("queue", 1)
    wait_for(lambda: engine.workload("queue").stopping == 0)
    assert len(engine.reported_state("queue")) == 1

    engine.scale("queue", 0)
    wait_for(lambda: not engine.reported_state())
    assert engine._reported_states._replicas == {}


def test_versions_with_different_fields_live_together(engine):
    engine.apply(deployment(2))
    states(engine, 2)
    engine.apply(deployment(2, OtherState(1, 0)))
    # Only the replica that is added has the new version.
    engine.scale("queue", 3)

    found = [[field.name for field in state.fields] for state in states(engine, 3)]
    assert found == [["pending", "phase"], ["pending", "phase"], ["pending", "errors"]]

    engine.rollout("queue")
    wait_for(
        lambda: [list(state.values) for state in engine.reported_state()]
        == [["pending", "errors"]] * 3
    )


class Flooding(LoopingProcessAgent):
    """Reports without a brake, and says how long its queue is."""

    done = 0

    def cycle(self):
        super().cycle()
        self.done += 1
        self.report_state(QueueState(self.done))

    @capability(description="Return the states reported and the messages waiting.")
    def look(self) -> list[int]:
        link: Any = self._pyorchestrate_link
        return [self.done, link._unwritten.qsize()]


def test_an_agent_that_never_stops_reporting_does_not_flood(engine, monkeypatch):
    received: list[int] = []
    keep = engine.message_router.on_state

    def count(key, report):
        received.append(report.values["pending"])
        keep(key, report)

    monkeypatch.setattr(engine.message_router, "on_state", count)
    engine.apply(DeploymentSpec("flood", AgentTemplate(Flooding), 1))
    engine.apply_service(ServiceSpec("flood", "flood"))
    wait_for(lambda: received)
    began, first = time.monotonic(), len(received)
    time.sleep(3)

    done, waiting = invoke(engine, "flood", "look")
    seconds = time.monotonic() - began

    assert done > 1000
    assert waiting <= 2
    assert 1 <= len(received) - first <= seconds + 1


def test_a_spawned_agent_reports(tmp_path):
    run_spawn_scenario("reported_state", tmp_path)


def test_the_command_answers_for_all_or_for_one(engine):
    engine.apply(deployment())
    states(engine)

    answer = send(engine, "reported_state")

    (replica,) = answer["replicas"]
    assert isinstance(replica.pop("at"), float)
    assert replica == {
        "workload": "queue",
        "agent": "queue",
        "attempt": 1,
        "ended": False,
        "fields": [
            {
                "name": "pending",
                "schema": {"type": "integer"},
                "description": "Messages waiting in the queue",
            },
            {
                "name": "phase",
                "schema": {"enum": ["idle", "busy"]},
                "description": None,
            },
        ],
        "values": {"pending": 3, "phase": "busy"},
    }
    assert send(engine, "reported_state", ["queue"]).keys() == answer.keys()
    assert refusal(lambda: send(engine, "reported_state", ["other"])).code == 404
    for wrong in ([1], ["queue", "queue"]):
        assert refusal(lambda: send(engine, "reported_state", wrong)).code == 400


@pytest.mark.parametrize(
    "name", ["production", "development", "read_only", "monitoring"]
)
def test_every_preset_allows_it(name):
    assert "reported_state" in CommandPermissions.get_preset(name)


def replica(agent: str, age: float, ended: bool = False, **values: Any) -> dict:
    fields = [{"name": name, "schema": {}, "description": None} for name in values]
    workload = agent.partition("-")[0]
    return {
        "workload": workload,
        "agent": agent,
        "attempt": 1,
        "ended": ended,
        "at": time.time() - age,
        "fields": fields,
        "values": values,
    }


def table(*replicas: dict) -> str:
    answer = {"status": "success", "data": {"replicas": list(replicas)}}
    return OutputFormatter.format_response("reported_state", answer)


def test_the_cli_shows_a_table_for_each_workload():
    assert table(
        replica("queue", 1.2, pending=42, note="two\nlines"),
        replica("queue-1", 125, True, pending=0, ok=True, left=None),
        replica("sync", 7300, done=1.5),
    ).splitlines() == [
        "queue",
        "AGENT    pending  note       ok    left  REPORTED",
        "queue    42       two lines  -     -     1s ago",
        "queue-1  0        -          true  null  2m ago, ended",
        "",
        "sync",
        "AGENT  done  REPORTED",
        "sync   1.5   2h ago",
    ]
    assert table() == "No agent has reported a state"
    assert json.loads(
        OutputFormatter.format_response(
            "reported_state", {"status": "success", "data": {"replicas": []}}, "json"
        )
    ) == {"replicas": []}


@pytest.mark.parametrize("named", [[], ["queue"]])
def test_the_cli_sends_the_command(named, monkeypatch, capsys):
    from PyOrchestrate.cli import CLIApplication, CommandClient

    sent: list[tuple[str, Any]] = []

    def answer(self, command, args=None, **options) -> dict:
        sent.append((command, args))
        return {"status": "success", "data": {"replicas": []}}

    monkeypatch.setattr(CommandClient, "send_command", answer)
    CLIApplication().run(["reported-state", *named])

    assert sent == [("reported_state", named)]
    assert capsys.readouterr().out == "No agent has reported a state\n"
