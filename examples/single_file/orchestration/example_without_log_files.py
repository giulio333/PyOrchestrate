"""Run agents that write no log on disk.

The orchestrator and each agent have a log file of their own, in ``logs``.
``LoggerFactory.set_defaults(to_file=False)`` turns all of them off: one call,
before the orchestrator is created, and nothing to change in the agents. It
helps in a container, or where the disk is read-only.

Run ``uv run python examples/single_file/orchestration/example_without_log_files.py``:
the messages of both agents are on the terminal, and there is no ``logs``
directory. Remove the call and run it again to see the files.
"""

from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.config import LoggerFactory


class Report(BaseProcessAgent):
    """Runs in a process of its own, which gets the setting too."""

    def execute(self) -> None:
        super().execute()
        self.logger.info("Report ready")


class Cleanup(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.logger.info("Nothing to clean")


def main() -> None:
    # Before the orchestrator, which opens its file as soon as it is created.
    LoggerFactory.set_defaults(to_file=False)

    # No client reads this one, so it opens no port either.
    orchestrator = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    orchestrator.start()
    orchestrator.apply(JobSpec("report", Report))
    orchestrator.apply(JobSpec("cleanup", Cleanup))
    orchestrator.join()


if __name__ == "__main__":
    main()
