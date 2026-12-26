#!/usr/bin/env python3
"""
Simple example of custom validation and usage of Orchestrator.
"""

from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.utilities.validation import ValidationPolicy, check
from PyOrchestrate.core.agent.base_agent import BaseProcessAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator


class SimpleAgent(BaseProcessAgent):
    """Minimal agent that only logs the threshold value."""

    class Config(BaseProcessAgent.Config):
        """Configuration with a threshold and a debug setting."""

        threshold: int = 10
        debug: bool = True
        validation_policy = ValidationPolicy(ignore_warnings=True, ignore_errors=False)

        @check("threshold", "Threshold must be between 0 and 30.")
        def threshold_in_range(self) -> bool:
            return 0 <= self.threshold <= 30

        @check("debug", "Debug mode is enabled.", severity="warning")
        def debug_is_off(self) -> bool:
            return not self.debug

    config: Config

    def execute(self):
        super().execute()

        for _ in range(self.config.threshold):
            self.logger.info(f"Current threshold: {self.config.threshold}")


if __name__ == "__main__":

    orchestrator = Orchestrator()
    orchestrator.start()
    try:
        orchestrator.apply(
            JobSpec(
                "simple_agent_error",
                AgentTemplate(
                    SimpleAgent, config=SimpleAgent.Config(threshold=150, debug=True)
                ),
            )
        )
    except ValueError as error:
        print(error)
    orchestrator.apply(
        JobSpec(
            "simple_agent_warning",
            AgentTemplate(
                SimpleAgent, config=SimpleAgent.Config(threshold=10, debug=True)
            ),
        )
    )
    orchestrator.apply(
        JobSpec(
            "simple_agent_ok",
            AgentTemplate(
                SimpleAgent, config=SimpleAgent.Config(threshold=10, debug=False)
            ),
        )
    )
    orchestrator.join()
