"""The work that ends: one agent for all the Jobs, which differ in configuration."""

from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.config import LoggerConfig

STEPS = 20


class BatchJob(BaseThreadAgent):
    """Does a piece of work in 20 steps, and says how far it is."""

    class Config(BaseThreadAgent.Config):
        logger_config = LoggerConfig(level="INFO")
        seconds: float = 20.0
        failing_attempts: int = 0
        error: str = "Something went wrong"

    config: Config

    def execute(self) -> None:
        """Do every step, then fail if this attempt is one that has to.

        Raises:
            RuntimeError: In the first `failing_attempts` attempts.
        """
        for step in range(1, STEPS + 1):
            if self.wait_for_stop(self.config.seconds / STEPS):
                return
            self.report_progress(step * 100 / STEPS)
        if self.runtime.attempt <= self.config.failing_attempts:
            raise RuntimeError(self.config.error)
        self.logger.info("Done")
