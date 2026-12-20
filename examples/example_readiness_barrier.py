"""Use an application-level readiness marker between two process Jobs."""

import multiprocessing
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PyOrchestrate import AgentTemplate, JobSpec

from PyOrchestrate.core.agent.periodic_agent import PeriodicProcessAgent
from PyOrchestrate.core.orchestrator import Orchestrator


class Database(PeriodicProcessAgent):
    """Agent that is not usable as soon as it starts."""

    class Config(PeriodicProcessAgent.Config):
        execution_interval = 0.5
        marker: Path
        limit = 4

    config: Config

    def setup(self):
        super().setup()

        self.logger.info("loading, not usable yet")
        time.sleep(2)  # whatever makes the agent slow to become usable

        # Releases every agent waiting on the barrier.
        self.config.marker.touch()
        self.logger.info("ready, other agents may proceed")

    def runner(self):
        self.logger.info("serving queries")


class Api(PeriodicProcessAgent):
    """Agent that must not run before the database is usable."""

    class Config(PeriodicProcessAgent.Config):
        execution_interval = 0.5
        marker: Path
        limit = 3

    config: Config

    def setup(self):
        super().setup()

        # Blocking here is safe: the orchestrator waits for `start_event`, which
        # is set before setup() runs, so agent_start_timeout does not apply.
        self.logger.info("waiting for the database")
        deadline = time.monotonic() + 30
        while not self.config.marker.exists():
            if self.control_events.stop_event.wait(0.1):
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("database did not become ready")

        self.logger.info("database is ready, starting to serve")

    def runner(self):
        self.logger.info("answering requests")


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    with TemporaryDirectory() as directory:
        marker = Path(directory) / "database-ready"
        engine = Orchestrator(
            Orchestrator.Config(enable_command_interface=False, max_workers=2)
        )
        engine.start()
        engine.apply(
            JobSpec("database", AgentTemplate(Database, Database.Config(marker=marker)))
        )
        engine.apply(JobSpec("api", AgentTemplate(Api, Api.Config(marker=marker))))
        engine.join()
