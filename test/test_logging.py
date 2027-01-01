"""The log files of real agents, in processes and in threads."""

import multiprocessing
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Event
import time

import psutil
import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent, PoolThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.utilities.logguru import LoggerFactory
from test.test_workload_lifecycle import wait_for

RUNNER = Path(__file__).with_name("logging_runner.py")
AGENTS = [
    "alone",
    "process",
    "own-state",
    "thread",
    "pool",
    "pool-process",
    "pool-thread",
]
LEVELS = ["TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    monkeypatch.setattr(LoggerFactory, "log_path_default", tmp_path)
    engine.start()
    try:
        yield engine
    finally:
        engine.shutdown()


def open_logs(directory: Path) -> set[str]:
    return {
        path.name
        for file in psutil.Process().open_files()
        if (path := Path(file.path)).parent == directory and path.suffix == ".log"
    }


class ClosingThread(BaseThreadAgent):
    def execute(self):
        super().execute()

    def on_close(self):
        self.logger.info(f"closed attempt {self.runtime.attempt}")


def test_a_retried_job_closes_its_file_after_on_close(engine, tmp_path):
    class Retry(ClosingThread):
        def execute(self):
            super().execute()
            if self.runtime.attempt == 1:
                raise RuntimeError("try again")

    engine.apply(JobSpec("retry-log", Retry, max_attempts=2))
    wait_for(lambda: engine.workload("retry-log").result is OutcomeKind.SUCCEEDED)
    lines = (tmp_path / "retry-log.log").read_text()
    assert "closed attempt 1" in lines
    assert "closed attempt 2" in lines
    assert not open_logs(tmp_path)


def test_a_shared_file_stays_open_for_a_replica_that_outlives_shutdown(
    engine, tmp_path
):
    release = Event()

    class Waiting(ClosingThread):
        def execute(self):
            super().execute()
            release.wait(10)

        def on_close(self):
            self.logger.info("replica closed")

    config = ClosingThread.Config(logger_config=LoggerConfig(filename="shared-log"))
    try:
        engine.apply(DeploymentSpec("replica", AgentTemplate(Waiting, config), 1))
        wait_for(lambda: engine.workload("replica").ready == 1)
        engine.apply(JobSpec("quick", AgentTemplate(ClosingThread, config)))
        wait_for(lambda: engine.workload("quick").result is OutcomeKind.SUCCEEDED)
        assert engine.shutdown(timeout=0)
        assert open_logs(tmp_path) == {"shared-log.log"}
    finally:
        release.set()
    wait_for(lambda: not open_logs(tmp_path))
    assert "replica closed" in (tmp_path / "shared-log.log").read_text()


def test_a_thread_pool_and_its_children_release_their_files(engine, tmp_path):
    config = PoolThreadAgent.Config(
        workloads=[JobSpec("child-log", ClosingThread)], execution_interval=0.01
    )
    engine.apply(JobSpec("pool-log", AgentTemplate(PoolThreadAgent, config)))
    wait_for(lambda: engine.workload("pool-log").result is OutcomeKind.SUCCEEDED)
    assert (tmp_path / "pool-log.log").exists()
    assert "closed attempt 1" in (tmp_path / "child-log.log").read_text()
    assert not open_logs(tmp_path)


def run_case(case: str, logs: Path, *more: str, cwd: Path | None = None) -> str:
    """Return what the agents wrote on the terminal, without the colours."""
    result = subprocess.run(
        [sys.executable, str(RUNNER), case, str(logs), *more],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return re.sub(r"\x1b\[\d+m", "", result.stderr)


def run(case: str, logs: Path, cwd: Path | None = None) -> Path:
    run_case(case, logs, cwd=cwd)
    return logs


@pytest.fixture(scope="module")
def default_logs(tmp_path_factory) -> Path:
    logs = tmp_path_factory.mktemp("defaults")
    three_days_ago = time.time() - 3 * 24 * 60 * 60
    for agent in AGENTS:
        old = logs / f"{agent}.old.log"
        old.touch()
        os.utime(old, (three_days_ago, three_days_ago))
    return run("defaults", logs)


@pytest.fixture(scope="module")
def level_logs(tmp_path_factory) -> Path:
    return run("levels", tmp_path_factory.mktemp("levels"))


@pytest.mark.parametrize("agent", AGENTS)
def test_the_default_directory_reaches_every_agent(default_logs, agent):
    assert (default_logs / f"{agent}.log").exists()


@pytest.mark.parametrize("agent", AGENTS)
def test_the_default_rotation_and_compression_reach_every_agent(default_logs, agent):
    assert list(default_logs.glob(f"{agent}.*.log.gz"))


@pytest.mark.parametrize("agent", AGENTS)
def test_the_default_retention_reaches_every_agent(default_logs, agent):
    assert not (default_logs / f"{agent}.old.log").exists()


def test_without_a_directory_the_files_go_to_logs_in_the_working_one(tmp_path):
    logs = run("no_directory", tmp_path / "logs", cwd=tmp_path)

    names = ["Orchestrator", "process", "thread", "pool", "pool-process", "pool-thread"]
    assert {log.name for log in logs.glob("*")} == {f"{name}.log" for name in names}


@pytest.mark.parametrize(
    "start_method",
    [
        "spawn",
        pytest.param(
            "fork",
            marks=pytest.mark.skipif(
                "fork" not in multiprocessing.get_all_start_methods(),
                reason="no fork on this platform",
            ),
        ),
    ],
)
def test_without_files_the_agents_write_only_on_the_terminal(tmp_path, start_method):
    terminal = run_case("no_files", tmp_path / "logs", start_method, cwd=tmp_path)

    assert list(tmp_path.iterdir()) == []
    for agent in AGENTS:
        if agent not in ("alone", "pool"):  # Not run, and a pool says nothing.
            assert f" | {agent} | said at INFO" in terminal


def levels_written(log: Path) -> list[str]:
    return [
        line.rpartition("said at ")[2]
        for line in log.read_text().splitlines()
        if "said at " in line
    ]


@pytest.mark.parametrize("flavour", ["process", "thread"])
@pytest.mark.parametrize("level", LEVELS)
def test_an_agent_writes_from_its_level_up(level_logs, flavour, level):
    written = levels_written(level_logs / f"{flavour}-{level}.log")

    assert written == LEVELS[LEVELS.index(level) :]


@pytest.mark.parametrize("flavour", ["process", "thread"])
@pytest.mark.parametrize(
    "name, level",
    [
        pytest.param("warn", "WARNING", id="name-of-the-standard-library"),
        pytest.param("unknown", "DEBUG", id="unknown-name"),
    ],
)
def test_a_name_loguru_does_not_know_keeps_its_level(level_logs, flavour, name, level):
    written = levels_written(level_logs / f"{flavour}-{name}.log")

    assert written == LEVELS[LEVELS.index(level) :]


def test_a_traceback_has_no_values_of_variables(tmp_path):
    terminal = run_case("failures", tmp_path)

    files = [(tmp_path / f"{name}.log").read_text() for name in ("process", "thread")]
    for written in (terminal, *files):
        assert "connect(password)" in written
        assert "RuntimeError: refused" in written
        assert "hunter2" not in written
