"""The log files of real agents, in processes and in threads."""

import multiprocessing
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest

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
