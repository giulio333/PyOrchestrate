from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.agent import PeriodicProcessAgent


class FileWriter(PeriodicProcessAgent):
    """Agent Class that logs a message periodically."""

    class Config(PeriodicProcessAgent.Config):
        """Process agent configuration class."""

        limit = 5
        execution_interval = 1
        directory: str = "/tmp"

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
    orchestrator.apply(JobSpec("FileWriter", FileWriter))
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
