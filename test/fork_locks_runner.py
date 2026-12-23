"""Fork agents while other threads hold a lock: see test_fork_locks.py.

A regression blocks the agents for good. The runner gives up on them and lets
the shutdown terminate them.
"""

import multiprocessing
import os
import sys
import tempfile
from threading import Event, Lock, Thread
import time

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    PoolProcessAgent,
)
from PyOrchestrate.core.orchestrator import channel_handler
from PyOrchestrate.utilities.logguru import LoggerFactory

ROUNDS = 40


class Printer(BaseProcessAgent):
    def setup(self):
        super().setup()
        sys.stdout.write("")  # Takes the lock of SlowStdout.

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()


class ProcessTask(BaseProcessAgent):
    def execute(self):
        super().execute()


class ThreadTask(BaseThreadAgent):
    def execute(self):
        super().execute()


class Pool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        workloads = [JobSpec("inner", AgentTemplate(ThreadTask))]

    config: Config


class SlowStdout:
    """Holds its lock while it flushes, like a stream with much to write."""

    def __init__(self) -> None:
        self._lock = Lock()

    def write(self, text: str) -> int:
        with self._lock:
            return len(text)

    def flush(self) -> None:
        with self._lock:
            time.sleep(0.3)


def wait_until(condition) -> bool:
    deadline = time.monotonic() + 15
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    return condition()


def starts(engine: Orchestrator, agent, replicas: int = 1) -> bool:
    engine.apply(DeploymentSpec("agents", AgentTemplate(agent), replicas))
    return wait_until(lambda: engine.workload("agents").ready == replicas)


def starts_while_held(engine: Orchestrator, agent, lock) -> bool:
    held = Event()

    def hold() -> None:
        with lock:
            held.set()
            time.sleep(1)

    Thread(target=hold, daemon=True).start()
    held.wait()
    return starts(engine, agent)


def logger_lock(engine: Orchestrator) -> bool:
    return starts_while_held(engine, Printer, LoggerFactory._lock)


def handlers_lock(engine: Orchestrator) -> bool:
    return starts_while_held(engine, Pool, channel_handler._live_handlers_lock)


def stdout_lock(engine: Orchestrator) -> bool:
    sys.stdout = SlowStdout()  # type: ignore[assignment]
    return starts(engine, Printer, 3)


def mixed_starts(engine: Orchestrator) -> bool:
    """Start thread agents, which open their log files, next to process ones."""
    for number in range(ROUNDS):
        names = []
        for agent in (ProcessTask, ThreadTask):
            for index in range(3):
                names.append(f"{agent.__name__}-{number}-{index}")
                engine.apply(JobSpec(names[-1], AgentTemplate(agent)))
        if not wait_until(
            lambda: all(engine.workload(name).result is not None for name in names)
        ):
            return False
    return True


CASES = {case.__name__: case for case in (logger_lock, handlers_lock, stdout_lock)}
CASES["mixed_starts"] = mixed_starts


def main(case: str) -> None:
    multiprocessing.set_start_method("fork")
    with tempfile.TemporaryDirectory() as logs:
        LoggerFactory.set_defaults(log_path=logs)
        engine = Orchestrator(
            Orchestrator.Config(
                enable_command_interface=False,
                run_mode=RunMode.DAEMON,
                max_workers=6,
            )
        )
        engine.start()
        started = CASES[case](engine)
        survivors = engine.shutdown()
    os.write(1, f"started: {started}, survivors: {survivors}\n".encode())


if __name__ == "__main__":
    main(sys.argv[1])
