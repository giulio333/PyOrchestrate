"""The agent that orchestrator.yaml runs. See README.md."""

from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability


class ReportWorker(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        suffix: str = "summarized"

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} {self.config.suffix}"
