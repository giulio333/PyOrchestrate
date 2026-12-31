"""Run agents whose terminal and files are looked at from outside: see test_agent_logs.py."""

import multiprocessing
import sys

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.utilities.logguru import LoggerFactory
from test.submitting import socket_address
from test.test_agent_logs import BreakingProcess, BreakingThread, SpeakingProcess


def main(allowed: str, folder: str) -> None:
    multiprocessing.set_start_method("spawn")
    LoggerFactory.set_defaults(log_path=folder)
    engine = Orchestrator(
        Orchestrator.Config(
            command_zmq_address=socket_address(folder), allowed_commands={allowed}
        )
    )
    engine.start()
    engine.apply(JobSpec("speaking", SpeakingProcess))
    engine.apply(JobSpec("breaking-process", BreakingProcess))
    engine.apply(JobSpec("breaking-thread", BreakingThread))
    engine.join()


if __name__ == "__main__":
    main(*sys.argv[1:])
