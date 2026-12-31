"""`ConsumerAgent`: wait for a message, handle it, and stop between one and the next."""

import math
from pathlib import Path
from queue import Queue
from threading import Event
import time
from typing import Any, Callable

from loguru import logger
import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    OutcomeKind,
    ServiceSpec,
    WorkloadSnapshot,
)
from PyOrchestrate.agent import (
    BaseThreadAgent,
    CapabilityError,
    ConsumerAgent,
    ConsumerProcessAgent,
    ConsumerThreadAgent,
    NonRecoverableException,
    capability,
)
from PyOrchestrate.config import ConfigValidationError
from PyOrchestrate.plugins import SocketType, ZeroMQPushPull
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

LONG = 60.0
"""Seconds that no test waits to the end."""


class Works:
    """Writes what happens in a file, which a process can do too.

    The messages are ready in its Config. Some of them say what goes wrong.
    """

    config: Any
    runtime: Any

    def say(self, text: str) -> None:
        with Path(self.config.path).open("a") as file:
            file.write(f"{text}\n")

    def setup(self) -> None:
        self.left = list(self.config.messages)

    def receive(self, timeout: float) -> str | None:
        if not self.left:
            return None
        message = self.left.pop(0)
        if message == "source broken":
            raise OSError("receive")
        return message

    def handle(self, message: str) -> None:
        self.say(f"handle {message}")
        if message == "useless":
            raise NonRecoverableException("no use")
        if message.startswith("bad"):
            raise ValueError(message)

    def done(self, message: str) -> None:
        self.say(f"done {message}")
        if message == "done breaks":
            raise OSError("done")

    def failed(self, message: str, error: Exception) -> None:
        self.say(f"failed {message}: {error!r}")
        if message == "bad breaks":
            raise OSError("failed")

    def on_close(self) -> None:
        self.say(f"closed {self.runtime.attempt}")


class WorksInThread(Works, ConsumerThreadAgent[str]):
    class Config(ConsumerThreadAgent.Config):
        path: str
        messages: list[str | None] = []
        receive_timeout = 0.01

    config: Config


class WorksInProcess(Works, ConsumerProcessAgent[str]):
    class Config(ConsumerProcessAgent.Config):
        path: str
        messages: list[str | None] = []
        receive_timeout = 0.01

    config: Config


FLAVOURS = [WorksInThread, WorksInProcess]
both = pytest.mark.parametrize("agent", FLAVOURS, ids=["thread", "process"])


@pytest.fixture
def run(tmp_path) -> Callable[..., tuple[WorkloadSnapshot, list[str]]]:
    """Run an agent as a Job, and return how it ended with what it wrote."""

    def run(agent: Any, *messages: str | None, attempts: int = 1, **settings: Any):
        said = tmp_path / "said"
        config = agent.Config(path=str(said), messages=list(messages), **settings)
        with running_engine() as engine:
            engine.apply(JobSpec("job", AgentTemplate(agent, config), attempts))
            # Not join(): an agent that never ends has to fail the test, not to hang it.
            wait_for(lambda: engine.workload("job").result)
            return engine.workload("job"), said.read_text().splitlines()

    return run


@both
def test_a_bad_message_does_not_stop_the_agent(run, agent):
    job, said = run(agent, "one", "bad", "two", limit=3)

    assert (job.result, job.attempts_started) == (OutcomeKind.SUCCEEDED, 1)
    assert said == [
        "handle one",
        "done one",
        "handle bad",
        "failed bad: ValueError('bad')",
        "handle two",
        "done two",
        "closed 1",
    ]


class Bare(ConsumerThreadAgent[str]):
    """Has only what a consumer has to have."""

    class Config(ConsumerThreadAgent.Config):
        limit = 2

    def receive(self, timeout: float) -> str | None:
        return "message"

    def handle(self, message: str) -> None:
        raise ValueError("cannot read it")


def test_the_error_is_logged_with_its_traceback():
    told: list[Any] = []
    with running_engine() as engine:
        sink = logger.add(told.append, format="{message}", level="ERROR")
        try:
            engine.apply(JobSpec("job", Bare))
            wait_for(lambda: engine.workload("job").result)
        finally:
            logger.remove(sink)
        assert engine.workload("job").result is OutcomeKind.SUCCEEDED

    assert len(told) == 2
    record = told[0].record
    assert "ValueError: cannot read it" in record["message"]
    assert isinstance(record["exception"].value, ValueError)
    assert "in handle" in str(told[0])


@pytest.mark.parametrize("message", ["", "0"])
def test_only_none_means_that_nothing_arrived(run, message):
    _, said = run(WorksInThread, message, limit=1)

    assert said == [f"handle {message}", f"done {message}", "closed 1"]


@both
def test_limit_counts_the_messages_handled_or_failed(run, agent):
    job, said = run(agent, None, "one", None, "bad", None, "two", "three", limit=3)

    assert job.result is OutcomeKind.SUCCEEDED
    handled = [line for line in said if line.startswith("handle")]
    assert handled == ["handle one", "handle bad", "handle two"]


def test_a_limit_of_zero_takes_nothing(run):
    job, said = run(WorksInThread, "one", limit=0)

    assert (job.result, said) == (OutcomeKind.SUCCEEDED, ["closed 1"])


@both
@pytest.mark.parametrize(
    ("message", "broken"),
    [
        ("source broken", "receive"),
        ("done breaks", "done"),
        ("bad breaks", "failed"),
    ],
)
def test_a_broken_source_fails_the_attempt(run, agent, message, broken):
    job, said = run(agent, message, "one", limit=2)

    assert (job.result, job.reason) == (OutcomeKind.FAILED, f"OSError: {broken}")
    assert "handle one" not in said
    assert said[-1] == "closed 1"


class Recovers(WorksInThread):
    """Its source works from the second attempt on."""

    def receive(self, timeout: float) -> str | None:
        if self.runtime.attempt == 1:
            raise OSError("no source")
        return super().receive(timeout)


def test_a_deployment_replaces_the_replica_whose_source_broke(tmp_path):
    said = tmp_path / "said"
    config = Recovers.Config(path=str(said), messages=["one"])
    with running_engine() as engine:
        engine.apply(DeploymentSpec("app", AgentTemplate(Recovers, config), 1))
        wait_for(lambda: said.exists() and "done one" in said.read_text())

    assert said.read_text().splitlines() == [
        "closed 1",
        "handle one",
        "done one",
        "closed 2",
    ]


@both
def test_a_non_recoverable_error_ends_the_job_without_another_attempt(run, agent):
    job, said = run(agent, "useless", "one", attempts=3)

    assert (job.result, job.attempts_started) == (OutcomeKind.FAILED, 1)
    assert job.reason == "NonRecoverableException: no use"
    assert said == [
        "handle useless",
        "failed useless: NonRecoverableException('no use')",
        "closed 1",
    ]


class ReceivesAtTheStop:
    """Has a message only when it is asked to stop."""

    config: Any
    wait_for_stop: Any
    stopping: bool

    def receive(self, timeout: float) -> str | None:
        self.say("waits")
        self.wait_for_stop(LONG)
        return "one"

    def handle(self, message: str) -> None:
        self.say(f"handle {message}, stopping: {self.stopping}")

    def done(self, message: str) -> None:
        self.say(f"done {message}")

    def say(self, text: str) -> None:
        with Path(self.config.path).open("a") as file:
            file.write(f"{text}\n")


class ReceivesAtTheStopInThread(ReceivesAtTheStop, ConsumerThreadAgent[str]):
    class Config(ConsumerThreadAgent.Config):
        path: str

    config: Config


class ReceivesAtTheStopInProcess(ReceivesAtTheStop, ConsumerProcessAgent[str]):
    class Config(ConsumerProcessAgent.Config):
        path: str

    config: Config


@pytest.mark.parametrize(
    "agent", [ReceivesAtTheStopInThread, ReceivesAtTheStopInProcess]
)
def test_a_message_received_as_the_stop_arrives_is_handled(tmp_path, agent):
    said = tmp_path / "said"
    config = agent.Config(path=str(said))
    with running_engine() as engine:
        engine.apply(JobSpec("job", AgentTemplate(agent, config)))
        wait_for(said.exists)
        engine.cancel("job")
        wait_for(lambda: engine.workload("job").result is OutcomeKind.CANCELLED)

    # Then it stops, without asking for another message.
    assert said.read_text().splitlines() == [
        "waits",
        "handle one, stopping: True",
        "done one",
    ]


class Pulls:
    """Waits on a real socket, and says when it starts and when it closes."""

    config: Any
    plugin: Any

    def receive(self, timeout: float) -> bytes | None:
        Path(self.config.path).touch()
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message: bytes) -> None: ...

    def on_close(self) -> None:
        Path(self.config.path).write_text("closed")


class PullsInThread(Pulls, ConsumerThreadAgent[bytes]):
    class Config(ConsumerThreadAgent.Config):
        path: str

    class Plugin(ConsumerThreadAgent.Plugin):
        zmq: ZeroMQPushPull

    config: Config
    plugin: Plugin


class PullsInProcess(Pulls, ConsumerProcessAgent[bytes]):
    class Config(ConsumerProcessAgent.Config):
        path: str

    class Plugin(ConsumerProcessAgent.Plugin):
        zmq: ZeroMQPushPull

    config: Config
    plugin: Plugin


@pytest.mark.parametrize("how", ["shutdown", "scale"])
@pytest.mark.parametrize("agent", [PullsInThread, PullsInProcess])
def test_a_stop_ends_the_wait_for_a_message(tmp_path, address, agent, how):
    file = tmp_path / "said"
    spec = DeploymentSpec(
        "app",
        agent,
        1,
        config=agent.Config(path=str(file)),
        plugin=agent.Plugin(zmq=ZeroMQPushPull(address, SocketType.PULL)),
    )
    with running_engine(agent_stop_timeout=LONG) as engine:
        engine.apply(spec)
        wait_for(file.exists)
        started = time.monotonic()
        if how == "scale":
            engine.scale("app", 0)
            wait_for(lambda: file.read_text() == "closed", LONG)
        else:
            engine.shutdown()
        # Nobody ends an agent before `agent_stop_timeout`: it stopped by itself.
        assert time.monotonic() - started < LONG / 2

    assert file.read_text() == "closed"


class Looks(ConsumerThreadAgent[str]):
    """Has a source with nothing to wait on: it looks and returns."""

    takes = 0.0

    def setup(self) -> None:
        self.looked: list[float] = []
        self.asked: list[float] = []
        self.has_looked = Event()

    def receive(self, timeout: float) -> str | None:
        self.looked.append(time.monotonic())
        self.asked.append(timeout)
        time.sleep(self.takes)
        self.has_looked.set()
        return None

    def handle(self, message: str) -> None: ...


def looks(times: int, receive_timeout: float) -> list[float]:
    """Return the seconds between a look at the source and the next one."""
    agent = Looks(config=Looks.Config(receive_timeout=receive_timeout))
    agent.start()
    try:
        wait_for(lambda: hasattr(agent, "looked") and len(agent.looked) > times)
    finally:
        agent.stop()
        agent.join(10)
    assert set(agent.asked) == {receive_timeout}
    return [after - before for before, after in zip(agent.looked, agent.looked[1:])]


def test_a_source_that_returns_early_is_not_asked_again_at_once():
    # The agent measures from just before receive(), the test inside it.
    assert min(looks(4, receive_timeout=0.1)) >= 0.1 - 0.03


def test_nothing_is_added_to_a_source_that_waits(monkeypatch):
    monkeypatch.setattr(Looks, "takes", 0.2)

    # Waiting for the whole time on top of the source would make it 0.4.
    assert min(looks(4, receive_timeout=0.2)) < 0.35


def test_a_stop_interrupts_the_rest_of_the_wait():
    agent = Looks(config=Looks.Config(receive_timeout=LONG))
    agent.start()
    try:
        wait_for(lambda: hasattr(agent, "has_looked") and agent.has_looked.is_set())
    finally:
        agent.stop()
    agent.join(LONG / 2)

    assert not agent.is_alive()
    assert len(agent.looked) == 1


class Slow(BaseThreadAgent):
    called = Event()

    def execute(self) -> None:
        self.wait_for_stop()

    @capability(description="Never answers in time", timeout=LONG)
    def answer(self) -> int:
        self.called.set()
        self.wait_for_stop()
        return 1


class Asks(ConsumerThreadAgent[str]):
    errors: Queue[Any] = Queue()

    def receive(self, timeout: float) -> str | None:
        return "one"

    def handle(self, message: str) -> None:
        self.call_service("slow", "answer", {}, timeout=LONG)

    def failed(self, message: str, error: Exception) -> None:
        assert isinstance(error, CapabilityError)
        self.errors.put((message, error.interrupted))


def test_a_message_whose_service_call_the_stop_ended_has_failed():
    """`interrupted` is how `failed()` tells it from a message that is bad."""
    Slow.called.clear()
    with running_engine() as engine:
        engine.apply(DeploymentSpec("slow", Slow, 1))
        engine.apply_service(ServiceSpec("slow", "slow"))
        wait_for(lambda: engine.capability_broker.is_ready("slow"))
        engine.apply(JobSpec("job", Asks))
        assert Slow.called.wait(10)
        engine.cancel("job")
        wait_for(lambda: engine.workload("job").result is OutcomeKind.CANCELLED)

    assert Asks.errors.get(timeout=10) == ("one", True)


class Holds(BaseThreadAgent):
    """Keeps the only replica of the Service busy."""

    def execute(self) -> None:
        self.call_service("slow", "answer", {}, timeout=LONG)


class AsksInLine(Asks):
    errors: Queue[Any] = Queue()

    def on_stop(self) -> None:
        # The orchestrator has refused the call by now, and the agent knows of the stop
        # only after this.
        time.sleep(0.3)


def test_a_stop_during_a_call_in_line_fails_one_message_only():
    Slow.called.clear()
    with running_engine() as engine:
        engine.apply(DeploymentSpec("slow", Slow, 1))
        engine.apply_service(ServiceSpec("slow", "slow"))
        wait_for(lambda: engine.capability_broker.is_ready("slow"))
        engine.apply(JobSpec("holds", Holds))
        assert Slow.called.wait(10)
        engine.apply(JobSpec("job", AsksInLine))
        wait_for(lambda: engine.capability_broker._queued)
        engine.cancel("job")
        wait_for(lambda: engine.workload("job").result is OutcomeKind.CANCELLED)

    assert AsksInLine.errors.get(timeout=10) == ("one", True)
    assert AsksInLine.errors.empty()


def test_the_defaults():
    config = ConsumerAgent.Config()

    assert (config.receive_timeout, config.limit) == (0.5, -1)
    config._validate()


@pytest.mark.parametrize(
    ("setting", "wrong"),
    [
        ("limit", -2),
        ("receive_timeout", 0),  # It would look at the source without a pause.
        ("receive_timeout", -1),
        ("receive_timeout", math.inf),  # It could not stop.
        ("receive_timeout", math.nan),
    ],
)
def test_a_wrong_setting_is_refused(setting, wrong):
    with pytest.raises(ConfigValidationError, match=setting):
        ConsumerAgent.Config(**{setting: wrong})._validate()


@pytest.mark.parametrize("missing", ["receive", "handle"])
def test_both_methods_have_to_be_written(missing):
    methods = {"receive": lambda self, timeout: None, "handle": lambda self, _: None}
    del methods[missing]
    agent = type("Half", (ConsumerThreadAgent,), methods)

    with pytest.raises(TypeError, match=missing):
        agent()
