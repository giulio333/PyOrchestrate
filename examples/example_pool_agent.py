"""Run finite child Jobs through a process pool with one inner slot."""

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import PeriodicThreadAgent, PoolProcessAgent


class Worker(PeriodicThreadAgent):
    def runner(self) -> None:
        self.logger.info("Working in {}", self.name)


if __name__ == "__main__":
    orchestrator = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    child = AgentTemplate(Worker, Worker.Config(limit=5, execution_interval=0.1))
    config = PoolProcessAgent.Config(
        execution_interval=0.1,
        workloads=[JobSpec("first", child), JobSpec("second", child)],
        orchestrator_config=Orchestrator.Config(
            max_workers=1, enable_command_interface=False
        ),
    )
    orchestrator.start()
    orchestrator.apply(JobSpec("pool", AgentTemplate(PoolProcessAgent, config)))
    orchestrator.join()
