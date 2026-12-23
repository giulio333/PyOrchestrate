"""Run a process Job while the main thread reads stdin: see test_stdin_reader.py.

A regression blocks the agent for good, so this runs in a process that the test
can kill.
"""

import multiprocessing
import select
import sys
from threading import Thread
import time

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, RunMode
from PyOrchestrate.core.agent import BaseProcessAgent

READERS = {"read": sys.stdin.read, "input": input}


class StdinReader(BaseProcessAgent):
    """Succeeds if its own standard input is empty."""

    def execute(self):
        super().execute()
        if sys.stdin.read():
            raise RuntimeError("the agent took the input of the main program")


def run_job(orchestrator: Orchestrator) -> None:
    # Once the byte is gone, the main thread is inside the read, with its lock.
    while select.select([sys.stdin], [], [], 0)[0]:
        time.sleep(0.01)
    orchestrator.apply(JobSpec("reader", AgentTemplate(StdinReader)))
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if orchestrator.workload("reader").result is not None:
            break
        time.sleep(0.01)
    print("job:", orchestrator.workload("reader").result, flush=True)


def main(reader: str) -> None:
    multiprocessing.set_start_method("fork")
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, run_mode=RunMode.DAEMON)
    )
    orchestrator.start()
    select.select([sys.stdin], [], [])
    Thread(target=run_job, args=(orchestrator,), daemon=True).start()
    READERS[reader]()
    print("survivors:", orchestrator.shutdown())


if __name__ == "__main__":
    main(sys.argv[1])
