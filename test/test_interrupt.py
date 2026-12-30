"""Ctrl+C in a terminal, which signals the program and its agents alike."""

from collections.abc import Iterator
from contextlib import contextmanager
import multiprocessing
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

import pytest

RUNNER = Path(__file__).with_name("interrupt_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork")
    if method in multiprocessing.get_all_start_methods()
]

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not hasattr(os, "killpg"), reason="needs process groups"),
    pytest.mark.parametrize("method", METHODS),
]


@contextmanager
def program(folder: Path, *args: str) -> Iterator[subprocess.Popen[str]]:
    """Run the runner in a process group of its own, and leave nothing of it."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    with open(folder / "stderr", "w") as stderr:
        process = subprocess.Popen(
            [sys.executable, str(RUNNER), *args, port],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            start_new_session=True,
        )
    try:
        yield process
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass  # Nobody left, or only who is about to go.
        process.communicate()


def wait_running(process: subprocess.Popen[str]) -> None:
    assert process.stdout is not None
    assert process.stdout.readline() == "running\n"
    time.sleep(0.5)  # Let the agent reach the wait on its stop event.


def press_ctrl_c(process: subprocess.Popen[str]) -> None:
    os.killpg(process.pid, signal.SIGINT)


def assert_nobody_left(process: subprocess.Popen[str]) -> None:
    """The group is empty: neither agents nor their children survive."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass  # macOS, for processes that ended and nobody has waited for.
        time.sleep(0.05)
    pytest.fail("some processes outlived the program")


@pytest.mark.parametrize("agent", ["Process", "Thread", "Pool"])
def test_ctrl_c_makes_join_stop_the_agents_and_return(tmp_path, method, agent):
    with program(tmp_path, method, agent, "join", "30") as process:
        wait_running(process)
        press_ctrl_c(process)
        output, _ = process.communicate(timeout=20)

        errors = (tmp_path / "stderr").read_text()
        assert "Traceback" not in errors + output
        assert "Lifecycle failed" not in errors + output
        lines = output.splitlines()
        assert lines[-1] == "joined"
        assert sorted(lines[:-1]) == ["closed", "stopped"]
        assert process.returncode == 0
        assert_nobody_left(process)


def test_second_ctrl_c_terminates_an_agent_that_does_not_stop(tmp_path, method):
    with program(tmp_path, method, "Deaf", "join", "60") as process:
        wait_running(process)
        press_ctrl_c(process)
        with pytest.raises(subprocess.TimeoutExpired):
            process.wait(2)
        press_ctrl_c(process)
        output, _ = process.communicate(timeout=15)

        assert "Traceback" not in (tmp_path / "stderr").read_text()
        assert output == "joined\n"
        assert process.returncode == 0
        assert_nobody_left(process)


@pytest.mark.parametrize("agent", ["DeafPool", "Launcher"])
def test_ctrl_c_leaves_nothing_of_what_an_agent_started(tmp_path, method, agent):
    with program(tmp_path, method, agent, "join", "1") as process:
        wait_running(process)
        press_ctrl_c(process)
        output, _ = process.communicate(timeout=20)

        assert output == "joined\n"
        assert_nobody_left(process)


@pytest.mark.parametrize("agent", ["Process", "Deaf"])
def test_ctrl_c_ends_a_program_that_never_joins(tmp_path, method, agent):
    with program(tmp_path, method, agent, "loop", "1") as process:
        wait_running(process)
        press_ctrl_c(process)
        output, _ = process.communicate(timeout=20)

        # Its own: nobody caught the KeyboardInterrupt of the main program.
        assert (tmp_path / "stderr").read_text().count("Traceback") == 1
        assert process.returncode == -signal.SIGINT
        if agent == "Process":
            assert "closed" in output.splitlines()
        assert_nobody_left(process)


def test_ctrl_c_ends_a_program_waiting_for_its_agents_at_exit(tmp_path, method):
    with program(tmp_path, method, "Process", "fall", "30") as process:
        wait_running(process)
        with pytest.raises(subprocess.TimeoutExpired):
            process.wait(1)
        press_ctrl_c(process)
        output, _ = process.communicate(timeout=20)

        assert "Traceback" not in (tmp_path / "stderr").read_text()
        assert "closed" in output.splitlines()
        assert_nobody_left(process)


def test_program_that_ends_still_waits_for_its_job(tmp_path, method):
    with program(tmp_path, method, "Task", "fall", "30") as process:
        output, _ = process.communicate(timeout=30)

        assert output == "done\n"
        assert process.returncode == 0
        assert_nobody_left(process)
