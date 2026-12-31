"""What the orchestrator collects of what its agents write."""

import errno
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, ClassVar

import loguru
import pytest
import zmq

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
)
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.logs.line import LogLine
from PyOrchestrate.core.logs.store import LogQuery
from PyOrchestrate.core.orchestrator import orchestrator as orchestrator_module
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.utilities.logguru import LoggerFactory
from test.processes import KILL, KILLED
from test.submitting import TEMPORARY, socket_address
from test.test_agent_classes_command import refusal, running, send
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

ROOT = Path(__file__).parent.parent


class Speaking:
    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        self.logger.debug("a detail")  # type: ignore[attr-defined]
        self.logger.info("working")  # type: ignore[attr-defined]
        self.logger.error("a problem")  # type: ignore[attr-defined]


class SpeakingProcess(Speaking, BaseProcessAgent):
    pass


class SpeakingThread(Speaking, BaseThreadAgent):
    pass


class WorkingThread(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.logger.info("all is well")


class Breaking:
    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        settings: dict[str, str] = {}
        settings["path"]


class BreakingProcess(Breaking, BaseProcessAgent):
    pass


class BreakingThread(Breaking, BaseThreadAgent):
    pass


class Chatting:
    """Its thread goes on writing after the agent has closed its logs."""

    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        until = time.monotonic() + 0.4

        def chat() -> None:
            while time.monotonic() < until:
                self.logger.info("chat")  # type: ignore[attr-defined]

        threading.Thread(target=chat).start()
        time.sleep(0.1)


class ChattingProcess(Chatting, BaseProcessAgent):
    pass


class ChattingThread(Chatting, BaseThreadAgent):
    pass


class Silencing:
    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        LoggerFactory.close_all()


class SilencingProcess(Silencing, BaseProcessAgent):
    pass


class SilencingThread(Silencing, BaseThreadAgent):
    pass


class Unbuildable:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        raise RuntimeError("no way")

    def execute(self) -> None: ...


class UnbuildableProcess(Unbuildable, BaseProcessAgent):
    pass


class UnbuildableThread(Unbuildable, BaseThreadAgent):
    pass


class Sleeping:
    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        self.logger.info("asleep")  # type: ignore[attr-defined]
        self.control_events.stop_event.wait()  # type: ignore[attr-defined]


class SleepingProcess(Sleeping, BaseProcessAgent):
    pass


class SleepingThread(Sleeping, BaseThreadAgent):
    pass


class LeavingProcess(BaseProcessAgent):
    def execute(self) -> None:
        super().execute()
        sys.exit(3)


class SlowToBuild(BaseThreadAgent):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        time.sleep(1)

    def execute(self) -> None: ...


class OwnLogger:
    """Has a logger of its own, which the framework accepts."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.logger = logging.getLogger("own")

    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        self.logger.info("mine")
        if self.config.logger_config.filename:  # type: ignore[attr-defined]
            raise ValueError("why")


class OwnLoggerProcess(OwnLogger, BaseProcessAgent):
    pass


class OwnLoggerThread(OwnLogger, BaseThreadAgent):
    pass


class OwnAttribute:
    """Uses for itself a name the framework might want."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._logs: list[str] = []

    def execute(self) -> None:
        super().execute()  # type: ignore[misc]
        self._logs.append("mine")


class OwnAttributeProcess(OwnAttribute, BaseProcessAgent):
    pass


class OwnAttributeThread(OwnAttribute, BaseThreadAgent):
    pass


class ResettingProcess(BaseProcessAgent):
    def execute(self) -> None:
        super().execute()
        loguru.logger.remove()
        raise ValueError("why")


CHILDREN = [
    JobSpec("process", SpeakingProcess),
    JobSpec("thread", SpeakingThread),
    JobSpec("unbuildable", UnbuildableThread),
]


class ProcessPool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        workloads = CHILDREN
        execution_interval = 0.01

    config: Config


class ThreadPool(PoolThreadAgent):
    class Config(PoolThreadAgent.Config):
        workloads = CHILDREN
        execution_interval = 0.01

    config: Config


class OuterPool(PoolThreadAgent):
    class Config(PoolThreadAgent.Config):
        workloads = [JobSpec("inner", ProcessPool)]
        execution_interval = 0.01

    config: Config


class CrowdedPool(PoolThreadAgent):
    class Config(PoolThreadAgent.Config):
        workloads = [JobSpec(f"child-{n:02}", SpeakingThread) for n in range(30)]
        execution_interval = 0.01

    config: Config


class SleepyPool(PoolThreadAgent):
    class Config(PoolThreadAgent.Config):
        workloads = [JobSpec("child", SleepingThread)]
        execution_interval = 0.01

    config: Config


class Remembering(BaseThreadAgent):
    logs: ClassVar[list[Any]] = []

    def execute(self) -> None:
        super().execute()
        self.logs.append(self._pyorchestrate_logs)


def both(process: type, thread: type) -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        "agent",
        [pytest.param(process, id="process"), pytest.param(thread, id="thread")],
    )


def lines(engine: Orchestrator, **query: Any) -> list[LogLine]:
    assert engine._log_collector is not None
    return [
        line for _, line in engine._log_collector.store.read(LogQuery(**query)).lines
    ]


def messages(engine: Orchestrator, **query: Any) -> list[str]:
    return [line.message for line in lines(engine, **query)]


def run_job(engine: Orchestrator, name: str, agent: Any) -> OutcomeKind | None:
    engine.apply(JobSpec(name, agent))
    wait_for(lambda: engine.workload(name).result is not None)
    return engine.workload(name).result


@pytest.fixture
def engine():
    with running() as orchestrator:
        yield orchestrator


@both(SpeakingProcess, SpeakingThread)
def test_lines_carry_the_workload_and_the_attempt(engine, agent):
    run_job(engine, "speaking", agent)
    wait_for(lambda: "a problem" in messages(engine))

    line = next(line for line in lines(engine) if line.message == "working")
    (ended,) = engine.event_bus.get_history(event_type="agent_terminated")
    assert (line.level, line.trace) == ("INFO", None)
    assert (line.source.agent, line.source.workload) == ("speaking", "speaking")
    assert line.source.instance_id == ended.data["instance_id"]
    assert (line.source.generation, line.source.pool) == (1, None)
    assert abs(line.t - time.time()) < 30


@both(SpeakingProcess, SpeakingThread)
def test_replicas_that_share_a_file_stay_apart(engine, agent):
    config = agent.Config(logger_config=LoggerConfig(filename="shared"))
    engine.apply(JobSpec("one", AgentTemplate(agent, config)))
    engine.apply(JobSpec("two", AgentTemplate(agent, config)))
    wait_for(lambda: messages(engine).count("a problem") == 2)

    for name in ("one", "two"):
        assert messages(engine, agent=name).count("working") == 1


@both(BreakingProcess, BreakingThread)
def test_a_crash_shows_where_it_came_from(engine, agent):
    run_job(engine, "breaking", AgentTemplate(agent))
    wait_for(lambda: lines(engine, min_level_no=40) != [])

    line = lines(engine, min_level_no=40)[0]
    assert line.message == "[breaking] Lifecycle failed: KeyError: 'path'"
    assert line.trace is not None
    assert line.trace.endswith("KeyError: 'path'")
    assert "test_agent_logs.py:" in line.trace


def test_the_terminal_and_the_files_do_not_change():
    """The lines of the agents are the same whether they are collected or not."""

    def written(allowed: str, folder: str) -> dict[str, list[str]]:
        result = subprocess.run(
            [sys.executable, "-m", "test.agent_logs_runner", allowed, folder],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        names = ("speaking", "breaking-process", "breaking-thread")
        # Without the time, which is the first of the fields.
        found = {
            name: [
                line.partition(" | ")[2]
                for line in result.stderr.splitlines()
                if f" | {name} | " in line
            ]
            for name in names
        }
        for name in names:
            text = Path(folder, f"{name}.log").read_text()
            found[f"{name}.log"] = [
                line.partition(" | ")[2] for line in text.splitlines()
            ]
        return found

    with (
        TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as one,
        TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as other,
    ):
        collected, plain = written("logs", one), written("ps", other)

    assert collected == plain
    assert any("Lifecycle failed" in line for line in plain["breaking-thread.log"])


@both(SpeakingProcess, SpeakingThread)
def test_lines_are_collected_without_log_files(tmp_path, monkeypatch, agent):
    monkeypatch.setattr(LoggerFactory, "log_path_default", tmp_path)
    monkeypatch.setattr(LoggerFactory, "to_file_default", False)
    with running() as engine:
        run_job(engine, "without-files", agent)
        wait_for(lambda: "a problem" in messages(engine))

    assert list(tmp_path.iterdir()) == []


@both(SpeakingProcess, SpeakingThread)
def test_debug_is_collected(engine, agent):
    run_job(engine, "speaking", agent)

    wait_for(lambda: "a problem" in messages(engine))
    assert "a detail" in messages(engine)


@both(SpeakingProcess, SpeakingThread)
def test_a_higher_level_can_be_asked_for(agent):
    with running(logs_collect_level="WARNING") as engine:
        run_job(engine, "speaking", agent)
        wait_for(lambda: messages(engine) != [])

        assert messages(engine) == ["a problem"]


@both(SpeakingProcess, SpeakingThread)
def test_the_level_of_the_agent_still_counts(engine, agent):
    config = agent.Config(logger_config=LoggerConfig("ERROR"))
    run_job(engine, "speaking", AgentTemplate(agent, config))
    wait_for(lambda: messages(engine) != [])

    assert messages(engine) == ["a problem"]


def test_the_lines_kept_can_be_fewer():
    with running(logs_lines_per_agent=2, logs_collect_level="INFO") as engine:
        run_job(engine, "speaking", SpeakingThread)

        assert messages(engine) == ["working", "a problem"]


@pytest.mark.parametrize(
    "options",
    [
        {"allowed_commands": "production"},
        {"allowed_commands": "read_only"},
        {"allowed_commands": "monitoring"},
        {"allowed_commands": {"ps"}},
        {"enable_command_interface": False},
    ],
    ids=str,
)
def test_nothing_is_collected_when_nobody_may_read_it(options):
    Remembering.logs.clear()
    with running(**options) as engine:
        run_job(engine, "remembering", Remembering)

        assert engine._log_collector is None
        assert Remembering.logs == [None]
        assert not any(item.name == "LogCollector" for item in threading.enumerate())


@both(OwnLoggerProcess, OwnLoggerThread)
@pytest.mark.parametrize("allowed", [{"logs"}, {"ps"}], ids=str)
def test_an_agent_with_a_logger_of_its_own_works_as_before(agent, allowed):
    failing = agent.Config(logger_config=LoggerConfig(filename="fail"))
    with running(allowed_commands=allowed) as engine:
        assert run_job(engine, "fine", agent) is OutcomeKind.SUCCEEDED
        run_job(engine, "failing", AgentTemplate(agent, failing))
        wait_for(lambda: reasons(engine))

        assert reasons(engine) == {"ValueError: why"}
        if engine._log_collector is not None:
            wait_for(lambda: lines(engine) != [])
            assert messages(engine) == ["ValueError: why"]


@both(OwnAttributeProcess, OwnAttributeThread)
@pytest.mark.parametrize("allowed", [{"logs"}, {"ps"}], ids=str)
def test_an_agent_can_have_an_attribute_called_logs(agent, allowed):
    with running(allowed_commands=allowed) as engine:
        assert run_job(engine, "own", agent) is OutcomeKind.SUCCEEDED


def test_an_orchestrator_that_cannot_collect_works_all_the_same(monkeypatch):
    def refuse(*_: object) -> None:
        raise zmq.ZMQError(errno.EACCES)

    monkeypatch.setattr(orchestrator_module, "LogCollector", refuse)
    with running() as engine:
        assert run_job(engine, "speaking", SpeakingThread) is OutcomeKind.SUCCEEDED
        error = refusal(lambda: send(engine, "logs"))

    assert error.code == 503
    assert str(error).startswith("The logs are not collected: ")


@pytest.mark.parametrize("allowed", [None, "development", {"logs"}], ids=str)
def test_who_may_read_the_logs_has_them_collected(allowed):
    with running(allowed_commands=allowed) as engine:
        assert engine._log_collector is not None


def test_the_collector_ends_with_the_orchestrator():
    with running():
        assert any(item.name == "LogCollector" for item in threading.enumerate())

    assert not any(item.name == "LogCollector" for item in threading.enumerate())


@both(ChattingProcess, ChattingThread)
def test_threads_of_an_agent_can_write_while_it_closes(engine, agent, capfd):
    outcome = run_job(engine, "chatting", agent)
    run_job(engine, "speaking", SpeakingThread)
    time.sleep(0.5)

    assert outcome is OutcomeKind.SUCCEEDED
    assert "chat" in messages(engine, agent="chatting")
    assert "chat" not in messages(engine, agent="speaking")
    assert "Logging error" not in capfd.readouterr().err


@both(SilencingProcess, SilencingThread)
def test_closing_every_logger_does_not_change_the_outcome(engine, agent):
    assert run_job(engine, "silencing", agent) is OutcomeKind.SUCCEEDED


@pytest.mark.parametrize(
    "field, value",
    [
        ("logs_collect_level", "LOUD"),
        ("logs_collect_level", 10),
        ("logs_lines_per_agent", 0),
        ("logs_lines_per_agent", 1.5),
        ("logs_lines_per_agent", True),
    ],
)
def test_the_settings_are_validated(field, value):
    with pytest.raises(ConfigValidationError) as raised:
        Orchestrator.Config(**{field: value})._validate()

    assert [item.field for item in raised.value.results] == [field]


def test_an_agent_used_alone_sends_nothing():
    agent = SpeakingThread(name="alone")
    agent.start()
    agent.join(10)

    assert agent._pyorchestrate_logs is None


def test_a_deployment_that_waits_to_start_again_is_alive(engine):
    engine.apply(DeploymentSpec("breaking", AgentTemplate(BreakingThread), 1))
    wait_for(lambda: lines(engine, min_level_no=40) != [])

    assert "breaking" in engine._controller.instance_names


# Agents that fail without a word


def reasons(engine: Orchestrator) -> set[str]:
    """What History says of the agents that failed."""
    errors = engine.event_bus.get_history(event_type="agent_error")
    return {event.data["error_message"] for event in errors if event.data}


@both(UnbuildableProcess, UnbuildableThread)
def test_a_constructor_that_fails_is_an_error(engine, agent):
    engine.apply(JobSpec("unbuildable", agent, max_attempts=2))
    wait_for(lambda: engine.workload("unbuildable").result is not None)
    wait_for(lambda: len(lines(engine)) == 2)

    first, second = lines(engine)
    assert "no way" in first.message
    assert ({first.message}, first.level) == (reasons(engine), "ERROR")
    assert first.by_orchestrator
    assert (first.source.agent, first.source.workload) == ("unbuildable",) * 2
    assert [first.source.generation, second.source.generation] == [1, 2]


@both(SpeakingProcess, SpeakingThread)
def test_an_agent_that_cannot_open_its_file_is_an_error(engine, agent):
    config = agent.Config(logger_config=LoggerConfig(filename=f"{__file__}/x"))
    run_job(engine, "speaking", AgentTemplate(agent, config))
    wait_for(lambda: lines(engine) != [])

    assert set(messages(engine, min_level_no=40)) == reasons(engine)


@both(BreakingProcess, BreakingThread)
def test_a_crash_the_level_of_the_agent_hides_is_an_error(engine, agent):
    config = agent.Config(logger_config=LoggerConfig("CRITICAL"))
    run_job(engine, "breaking", AgentTemplate(agent, config))
    wait_for(lambda: lines(engine) != [])

    assert messages(engine) == ["KeyError: 'path'"]


def test_a_crash_after_the_agent_reset_loguru_is_an_error(engine):
    run_job(engine, "resetting", ResettingProcess)
    wait_for(lambda: lines(engine, min_level_no=40) != [])

    assert messages(engine, min_level_no=30) == [
        "The agent removed the sinks of loguru: what it wrote later is not here",
        "ValueError: why",
    ]


def test_a_killed_process_is_an_error(engine):
    engine.apply(DeploymentSpec("sleeping", SleepingProcess, 1))
    wait_for(lambda: "asleep" in messages(engine))
    entry = engine.memory.get_agent("sleeping")
    os.kill(entry.instance.pid, KILL)
    wait_for(lambda: lines(engine, min_level_no=40) != [])

    line = lines(engine, min_level_no=40)[0]
    assert line.message == (
        f"Process exited unexpectedly with exit code {KILLED} "
        "(its last lines may be missing)"
    )
    assert (line.by_orchestrator, line.source.generation) == (True, 1)


def test_a_start_that_takes_too_long_is_an_error():
    with running(agent_start_timeout=0.2) as engine:
        engine.apply(JobSpec("slow", SlowToBuild))
        wait_for(lambda: lines(engine, min_level_no=40) != [])

        assert set(messages(engine, min_level_no=40)) == reasons(engine)


@both(BreakingProcess, BreakingThread)
def test_a_failure_the_agent_told_is_not_told_twice(engine, agent):
    run_job(engine, "breaking", agent)
    time.sleep(1.3)  # What the orchestrator adds may come a second later.

    assert messages(engine, min_level_no=30) == [
        "[breaking] Lifecycle failed: KeyError: 'path'"
    ]


def test_an_exit_from_the_code_is_told_once(engine):
    assert run_job(engine, "leaving", LeavingProcess) is OutcomeKind.FAILED
    time.sleep(1.3)

    assert messages(engine, min_level_no=30) == [
        "[leaving] Lifecycle failed: SystemExit: 3"
    ]


@both(SleepingProcess, SleepingThread)
def test_a_replica_asked_to_stop_leaves_no_error(engine, agent):
    engine.apply(DeploymentSpec("sleeping", agent, 1))
    wait_for(lambda: "asleep" in messages(engine))
    engine.scale("sleeping", 0)
    wait_for(lambda: engine.memory.get_agent("sleeping") is None)
    time.sleep(1.3)

    assert messages(engine, min_level_no=30) == []


# The children of a pool


@both(ProcessPool, ThreadPool)
def test_the_children_of_a_pool_are_collected_outside(engine, agent):
    engine.apply(JobSpec("pool", agent))
    names = {"pool/process", "pool/thread"}
    wait_for(
        lambda: names
        <= {line.source.agent for line in lines(engine) if line.message == "a problem"}
    )

    for line in lines(engine):
        if line.source.agent in names:
            assert (line.source.workload, line.source.pool) == ("pool", "pool")
    for name in names:
        assert messages(engine, agent=name).count("working") == 1


@both(ProcessPool, ThreadPool)
def test_a_child_that_fails_without_a_word_is_an_error(engine, agent):
    engine.apply(JobSpec("pool", agent))
    child = "pool/unbuildable"
    wait_for(lambda: lines(engine, agent=child, min_level_no=40) != [])

    (line,) = lines(engine, agent=child, min_level_no=40)
    assert "no way" in line.message
    assert line.by_orchestrator


def test_a_pool_inside_a_pool(engine):
    engine.apply(JobSpec("outer", OuterPool))
    for name in ("outer/inner/process", "outer/inner/thread"):
        wait_for(lambda: "a problem" in messages(engine, agent=name))

        source = lines(engine, agent=name)[0].source
        assert (source.workload, source.pool) == ("outer", "outer")


def test_the_command_interface_of_a_pool_does_not_collect(engine):
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as folder:
        inner = Orchestrator.Config(command_zmq_address=socket_address(folder))
        config = SleepyPool.Config(orchestrator_config=inner)
        engine.apply(JobSpec("pool", AgentTemplate(SleepyPool, config)))
        wait_for(lambda: "asleep" in messages(engine, agent="pool/child"))
        pool = engine.memory.get_agent("pool").instance.orchestrator

        assert pool._log_collector is None
        error = refusal(lambda: send(pool, "logs"))
        assert (error.code, str(error)) == (
            409,
            "The logs are collected by the orchestrator that runs this pool",
        )
        engine.shutdown()


def test_the_children_that_ended_make_room(engine):
    run_job(engine, "pool", CrowdedPool)
    wait_for(lambda: "a problem" in messages(engine, agent="pool/child-29"))

    kept = {line.source.agent for line in lines(engine)} - {"pool"}
    assert 20 <= len(kept) <= 25  # The last twenty, and those at work with the last.


def test_the_lines_of_a_job_that_succeeded_outlive_the_failed_ones(engine):
    for number in range(20):
        run_job(engine, f"failed-{number}", BreakingThread)
    run_job(engine, "succeeded", WorkingThread)
    run_job(engine, "another", WorkingThread)
    wait_for(lambda: "all is well" in messages(engine, agent="another"))

    assert "all is well" in messages(engine, agent="succeeded")
    assert messages(engine, agent="failed-0")


def test_a_pool_whose_logs_are_not_collected_has_silent_children():
    with running(allowed_commands={"ps"}) as engine:
        assert run_job(engine, "pool", ThreadPool) is not None
        assert engine._log_target is None


def test_a_pool_used_alone_collects_for_its_own_command_interface():
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as folder:
        inner = Orchestrator.Config(command_zmq_address=socket_address(folder))
        pool = SleepyPool(
            name="pool", config=SleepyPool.Config(orchestrator_config=inner)
        )
        pool.start()
        try:
            wait_for(lambda: pool._orchestrator and pool.orchestrator._log_collector)
            wait_for(lambda: "asleep" in messages(pool.orchestrator, agent="child"))
        finally:
            pool.stop()
            pool.join(10)
