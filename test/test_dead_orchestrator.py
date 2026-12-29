"""What happens to the process agents when their orchestrator dies."""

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

import psutil
import pytest

from test.dead_orchestrator_runner import STOP_TIMEOUT

RUNNER = Path(__file__).with_name("dead_orchestrator_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]
COOPERATIVE = ("waiting", "looping", "periodic")

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="needs POSIX")


class Program:
    """An orchestrator in a process group of its own, with its agents."""

    def __init__(self, folder: Path, method: str, case: str) -> None:
        self.folder = folder
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = str(listener.getsockname()[1])
        with open(folder / "output", "w") as output:
            self.process = subprocess.Popen(
                [sys.executable, str(RUNNER), method, case, port],
                cwd=folder,
                env={**os.environ, "TOLD": str(folder)},
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                start_new_session=True,
            )

    def told(self, agent: str, what: str) -> bool:
        return (self.folder / f"{agent}.{what}").exists()

    def agent(self, name: str) -> psutil.Process:
        self.wait_until(lambda: self.told(name, "pid"), 60)
        return psutil.Process(int((self.folder / f"{name}.pid").read_text()))

    def kill(self, number: int) -> None:
        """Send a signal to the orchestrator only."""
        self.process.send_signal(number)
        assert self.process.wait(10) == -number

    def wait_until(self, condition, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= deadline:
                pytest.fail(
                    f"it did not happen: {(self.folder / 'output').read_text()}"
                )
            time.sleep(0.02)

    def is_empty(self) -> bool:
        """Tell whether nobody of the group is left, helpers of Python included."""
        try:
            os.killpg(self.process.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass  # macOS, for processes that ended and nobody has waited for.
        return False


@contextmanager
def program(folder: Path, method: str, case: str) -> Iterator[Program]:
    running = Program(folder, method, case)
    try:
        yield running
    finally:
        try:
            os.killpg(running.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass  # Nobody left, or only who is about to go.
        running.process.wait()


def alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@pytest.mark.parametrize(
    "method, number",
    [
        *((method, "SIGKILL") for method in METHODS),
        *((METHODS[0], number) for number in ("SIGTERM", "SIGHUP")),
    ],
)
def test_agents_stop_when_their_orchestrator_dies(tmp_path, method, number):
    with program(tmp_path, method, "agents") as running:
        deaf = running.agent("deaf")
        agents = [running.agent(name) for name in COOPERATIVE]

        running.kill(signal.Signals[number])

        # Before anybody is ended by force, so none of them was. And nobody had to
        # wait for the one that ignores its stop.
        running.wait_until(lambda: not any(map(alive, agents)), STOP_TIMEOUT - 1)
        assert alive(deaf)
        for name in COOPERATIVE:
            assert running.told(name, "closed")
            assert running.told(name, "finalized")
            assert not running.told(name, "on_stop")
        running.wait_until(running.is_empty, 8)
        assert not running.told("deaf", "closed")
        assert "Traceback" not in (tmp_path / "output").read_text()


@pytest.mark.parametrize("dies", ["pool", "orchestrator"])
@pytest.mark.parametrize("method", METHODS)
def test_agents_of_a_pool_stop_too(tmp_path, method, dies):
    with program(tmp_path, method, "pool") as running:
        children = [running.agent(name) for name in ("waiting", "looping")]
        pool = running.agent("pool")
        if dies == "pool":
            pool.kill()
        else:
            running.kill(signal.SIGKILL)

        agents = [*children, pool]
        running.wait_until(lambda: not any(map(alive, agents)), STOP_TIMEOUT - 1)

        for name in ("waiting", "looping"):
            assert running.told(name, "closed")
            assert running.told(name, "finalized")
        # The pool stops its agents as in any shutdown, unless it is dead too.
        assert running.told("pool", "closed") is (dies == "orchestrator")
        assert running.told("waiting", "on_stop") is (dies == "orchestrator")
        assert "Traceback" not in (tmp_path / "output").read_text()


def test_pool_does_not_leave_an_agent_that_ignores_its_stop(tmp_path):
    with program(tmp_path, METHODS[0], "deaf pool") as running:
        running.agent("deaf")

        running.kill(signal.SIGKILL)

        # The limit of the pool and then, at worst, the one of its agent.
        running.wait_until(running.is_empty, 2 * STOP_TIMEOUT + 5)


@pytest.mark.parametrize("method", METHODS)
def test_agent_started_without_an_orchestrator_goes_on(tmp_path, method):
    with program(tmp_path, method, "no orchestrator") as running:
        agent = running.agent("waiting")

        running.kill(signal.SIGKILL)

        time.sleep(2)  # An orchestrator would have been missed by now.
        assert alive(agent)
        assert not running.told("waiting", "closed")
