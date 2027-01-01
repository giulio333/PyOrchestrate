"""Run agents that write logs, in a fresh interpreter that spawns, unless told to fork.

See test_logging.py. The defaults are set by `main()` and not on import: a
spawned process imports this module again, and would set them by itself.
"""

import multiprocessing
from pathlib import Path
import sys
from typing import get_args, get_type_hints

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    PoolProcessAgent,
)
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.utilities.logguru import LoggerFactory

LEVELS = get_args(get_type_hints(LoggerConfig)["level"])


class SpeakingProcess(BaseProcessAgent):
    def execute(self):
        super().execute()
        for level in LEVELS:
            self.logger.log(level, f"said at {level}")


class OwnState(SpeakingProcess):
    """Chooses what goes to its process, as an agent with a lock has to."""

    def __getstate__(self):
        return self.__dict__.copy()


class SpeakingThread(BaseThreadAgent):
    def execute(self):
        super().execute()
        for level in LEVELS:
            self.logger.log(level, f"said at {level}")


def connect(password: str) -> None:
    raise RuntimeError("refused")


def log_a_failure(agent: BaseProcessAgent | BaseThreadAgent) -> None:
    # Joined here: written whole, it would be in the line of code of the traceback.
    password = "".join(("hun", "ter2"))
    try:
        connect(password)
    except RuntimeError:
        agent.logger.exception("cannot connect")


class FailingProcess(BaseProcessAgent):
    def execute(self):
        super().execute()
        log_a_failure(self)


class FailingThread(BaseThreadAgent):
    def execute(self):
        super().execute()
        log_a_failure(self)


class Pool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        workloads = [
            JobSpec("pool-process", SpeakingProcess),
            JobSpec("pool-thread", SpeakingThread),
        ]
        execution_interval = 0.01

    config: Config


def run_jobs(*jobs: JobSpec) -> None:
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=8)
    )
    engine.start()
    for job in jobs:
        engine.apply(job)
    engine.join()


def defaults(logs: Path) -> None:
    alone = SpeakingProcess(name="alone")
    # Every message starts a new file, so that each agent compresses the previous
    # one and deletes what is older than the retention.
    LoggerFactory.set_defaults(
        log_path=logs, rotation="1 B", retention="1 day", compression="gz"
    )
    alone.start()
    alone.join()
    run_jobs(
        JobSpec("process", SpeakingProcess),
        JobSpec("own-state", OwnState),
        JobSpec("thread", SpeakingThread),
        JobSpec("pool", Pool),
    )


def no_directory(logs: Path) -> None:
    run_jobs(
        JobSpec("process", SpeakingProcess),
        JobSpec("thread", SpeakingThread),
        JobSpec("pool", Pool),
    )


def no_files(logs: Path) -> None:
    LoggerFactory.set_defaults(to_file=False)
    run_jobs(
        JobSpec("process", SpeakingProcess),
        JobSpec("own-state", OwnState),
        JobSpec("thread", SpeakingThread),
        JobSpec("pool", Pool),
    )


def levels(logs: Path) -> None:
    LoggerFactory.set_defaults(log_path=logs)
    run_jobs(
        *(
            JobSpec(
                f"{flavour}-{level}",
                AgentTemplate(agent, agent.Config(logger_config=LoggerConfig(level))),
            )
            for flavour, agent in (
                ("process", SpeakingProcess),
                ("thread", SpeakingThread),
            )
            for level in (*LEVELS, "warn", "unknown")
        )
    )


def failures(logs: Path) -> None:
    LoggerFactory.set_defaults(log_path=logs)
    run_jobs(JobSpec("process", FailingProcess), JobSpec("thread", FailingThread))


def main(case: str, logs: str, start_method: str = "spawn") -> None:
    multiprocessing.set_start_method(start_method)
    cases = {
        "defaults": defaults,
        "no_directory": no_directory,
        "no_files": no_files,
        "levels": levels,
        "failures": failures,
    }
    cases[case](Path(logs))


if __name__ == "__main__":
    main(*sys.argv[1:])
