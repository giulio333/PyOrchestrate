from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.orchestrator import Orchestrator
from PyOrchestrate.core.agent.periodic_agent import PeriodicProcessAgent


class FileWriter(PeriodicProcessAgent):
    """Agent Class that logs a message periodically."""

    class Config(PeriodicProcessAgent.Config):
        """Process agent configuration class."""

        limit = 5
        execution_interval = 1
        directory = "/tmp"

    config: Config

    def setup(self):
        """
        Setup method for the agent.
        """
        super().setup()
        self.logger.info(f"FileWriter {self.name} initialized. pid={self.pid}")
        self.logger.info(f"Working with directory: {self.config.directory}")

    def runner(self):
        """
        Runner method for the agent.
        """
        self.logger.info("Doing some work")


if __name__ == "__main__":
    orchestrator = Orchestrator()

    # register agents
    orchestrator.start()
    orchestrator.apply(JobSpec("FileWriter", AgentTemplate(FileWriter)))
    orchestrator.apply(
        JobSpec(
            "FileWriter2",
            AgentTemplate(
                FileWriter,
                config=FileWriter.Config(execution_interval=0.2, directory="/tmp2"),
            ),
        )
    )

    # wait for agent to complete
    orchestrator.join()
