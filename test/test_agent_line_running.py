"""The lines between the agents and a running orchestrator."""

import contextlib
import gc
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event, Thread
import time

import psutil
import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, ServiceSpec
from PyOrchestrate.config import LoggerConfig
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import AttemptKey, OutcomeKind
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.messages import Heartbeat
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.utilities.logguru import LoggerFactory
from test.submitting import invoke
from test.test_agent_line import a_fork_waits, ends_soon
from test.test_internal_service import running_engine

pytestmark = pytest.mark.slow

RUNNER = Path(__file__).with_name("orphan_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]


class Plain(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class Echo(Plain):
    @capability(description="Return the text", timeout=20)
    def echo(self, text: str) -> str:
        return text


class SaysFiveThings:
    def execute(self):
        super().execute()
        for _ in range(5):
            self.send_message(Heartbeat())


class ProcessTalker(SaysFiveThings, BaseProcessAgent):
    pass


class ThreadTalker(SaysFiveThings, BaseThreadAgent):
    pass


def wait_until(condition, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise TimeoutError("condition did not become true")
        time.sleep(0.01)


def deploy(engine, name: str, agent, replicas: int = 1) -> None:
    engine.apply_service(ServiceSpec(name, name))
    engine.apply(DeploymentSpec(name, AgentTemplate(agent), replicas))
    wait_until(lambda: engine.workload(name).ready == replicas)


def echo(engine, service: str, text: str) -> str:
    return invoke(
        engine,
        service,
        "echo",
        {"text": text},
        allow_side_effects=False,
        timeout=20,
    )


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="needs SIGSTOP")
def test_frozen_replica_does_not_slow_down_the_others():
    with running_engine() as engine:
        deploy(engine, "frozen", Echo)
        deploy(engine, "free", Echo)
        pid = engine.memory.get_agent("frozen").instance.pid
        big = "x" * 5_000_000
        answers: list[str] = []
        os.kill(pid, signal.SIGSTOP)
        try:
            caller = Thread(target=lambda: answers.append(echo(engine, "frozen", big)))
            caller.start()
            time.sleep(0.3)  # Its line is full, with most of the request to go.

            started = time.monotonic()
            for number in range(100):
                assert echo(engine, "free", str(number)) == str(number)
            assert time.monotonic() - started < 5
            assert answers == []
        finally:
            os.kill(pid, signal.SIGCONT)
        caller.join(20)
        assert answers == [big]


@pytest.mark.parametrize("talker", [ProcessTalker, ThreadTalker])
def test_last_words_count_while_the_orchestrator_waits_for_them(talker, monkeypatch):
    heard: list[str] = []
    waited = Event()
    with running_engine() as engine:
        engine.register_event(
            OrchestratorEvent.AGENT_HEARTBEAT,
            lambda agent_name: heard.append(agent_name),
        )
        router = engine.message_router._channel_handler
        assert router is not None
        handle, finish = router.message_handler, engine.msg_channel.finish

        def wait_in_vain_once(key: AttemptKey) -> None:
            # Two parts of the orchestrator wait, one after the other. The time of the
            # first is over before a heartbeat is handled; the second has all it needs.
            finish(key, timeout=20 if waited.is_set() else 0.1)
            waited.set()

        def handle_late(received: tuple[AttemptKey, object]) -> None:
            if isinstance(received[1], Heartbeat):
                assert waited.wait(20)
            handle(received)

        monkeypatch.setattr(engine.msg_channel, "finish", wait_in_vain_once)
        monkeypatch.setattr(router, "message_handler", handle_late)

        engine.apply(JobSpec("talker", AgentTemplate(talker)))

        wait_until(lambda: engine.workload("talker").result is not None)
        assert engine.workload("talker").result is OutcomeKind.SUCCEEDED
        wait_until(lambda: not engine.memory.agents)
    # The engine has shut down: every event has been published.
    assert len(heard) == 5


@pytest.mark.skipif(not hasattr(psutil.Process, "num_fds"), reason="needs POSIX")
def test_line_takes_the_same_files_for_every_agent_and_gives_them_back():
    process = psutil.Process()
    with running_engine() as engine:
        deploy(engine, "warm up", Echo)
        echo(engine, "warm up", "")
        gc.collect()  # Not in the middle: other tests may have left files to it.
        taken = []
        for name, agent in (("plain", Plain), ("serving", Echo)):
            before = process.num_fds()
            deploy(engine, name, agent, replicas=3)
            taken.append(process.num_fds() - before)
            engine.scale(name, 0)
            wait_until(lambda: len(engine.memory.agents) == 1)
            wait_until(lambda: process.num_fds() <= before)
        assert taken[0] == taken[1]


@pytest.fixture
def few_log_lines():
    """The configuration of an engine that writes only what goes wrong."""
    LoggerFactory.close_all()  # The console keeps the level of the first logger.
    yield LoggerConfig(level="WARNING")
    LoggerFactory.close_all()


@pytest.mark.skipif("fork" not in METHODS, reason="it takes a fork")
def test_log_sink_can_apply_a_workload_while_a_process_is_forked(few_log_lines):
    names = ("before", "from the sink")
    applied = []

    def apply(name: str) -> None:
        job = JobSpec(name, AgentTemplate(ProcessTalker))
        applied.append(ends_soon(lambda: engine.apply(job)))

    # Few, because a fork that waits for a sink stops who writes to any other.
    with running_engine(logger_config=few_log_lines) as engine:
        with a_fork_waits(lambda: apply("from the sink")):
            apply("before")

        assert applied == [True, True]
        for name in names:
            wait_until(lambda: engine.workload(name).result is OutcomeKind.SUCCEEDED)


@pytest.mark.skipif(os.name != "posix", reason="kills with a signal")
@pytest.mark.parametrize("case", ["agents", "pool", "in a pool"])
@pytest.mark.parametrize("method", METHODS)
def test_agent_does_not_wait_for_an_orchestrator_that_is_dead(method, case, tmp_path):
    runner = subprocess.Popen(
        [sys.executable, str(RUNNER), method, str(tmp_path), case],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def process(name: str) -> psutil.Process:
        wait_until(lambda: list(tmp_path.glob(f"{name}.*")), 60)
        return psutil.Process(int(next(tmp_path.glob(f"{name}.*")).suffix[1:]))

    def ended(agent: psutil.Process) -> bool:
        # Nobody may be there to collect its exit code.
        try:
            return agent.status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return True

    try:
        first, second = process("first"), process("second")
        others = {"agents": ["helper"], "pool": ["helper", "task"], "in a pool": []}
        for name in others[case]:
            process(name)
        if case == "in a pool":
            process("pool").kill()
        else:
            runner.kill()
            runner.wait(10)

        (tmp_path / "end first").touch()
        (tmp_path / "end task").touch()

        wait_until(lambda: ended(first), 10)
        assert not ended(second)
    finally:
        runner.kill()
        for file in tmp_path.glob("*.*"):
            with contextlib.suppress(psutil.NoSuchProcess):
                psutil.Process(int(file.suffix[1:])).kill()
