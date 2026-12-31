"""Start an agent only when what it needs is there, with ``depends_on``.

``api`` is applied first, but waits for two workloads: ``migrate``, a Job, has to
succeed, and ``database``, a Deployment, has to be ready.
"""

import time

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, ServiceSpec
from PyOrchestrate.agent import BaseThreadAgent, LoopingThreadAgent, capability


class Migrate(BaseThreadAgent):
    """Work that has to be done once."""

    def execute(self) -> None:
        time.sleep(1)
        self.logger.info("tables are there")


class Database(LoopingThreadAgent):
    """An agent that is slow to become ready."""

    def setup(self) -> None:
        time.sleep(2)  # ready once setup() returns

    def cycle(self) -> None:
        time.sleep(0.1)

    @capability(description="Number of users.")
    def users(self) -> int:
        return 3


class Api(LoopingThreadAgent):
    """It can call the database at once, in its own setup()."""

    def setup(self) -> None:
        users = self.call_service("database", "users", {})
        self.logger.info(f"ready, with {users} users")

    def cycle(self) -> None:
        time.sleep(0.1)


if __name__ == "__main__":
    with Orchestrator(enable_command_interface=False) as engine:
        engine.apply_service(ServiceSpec("database", workload="database"))
        engine.apply(DeploymentSpec("api", Api, depends_on=["database", "migrate"]))
        engine.apply(DeploymentSpec("database", Database))
        engine.apply(JobSpec("migrate", Migrate))

        while not (api := engine.workload("api")).ready:
            waits = [f"{item.name} {item.reason}" for item in api.waiting_for]
            print("api waits:", ", ".join(waits) or "starting")
            time.sleep(0.5)
        print("api is ready, attempts:", api.attempts_started)
        # The Deployments have no end: without this the block would wait for Ctrl+C.
        engine.shutdown()
