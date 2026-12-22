"""The agents of a YAML manifest: orchestrator.yaml decides how they run.

From this directory:

    uv run --extra manifest --extra web pyorchestrate validate \\
        -f orchestrator.yaml --agents agents
    uv run --extra manifest --extra web pyorchestrate run \\
        -f orchestrator.yaml --agents agents

Then, from another terminal:

    curl -sS http://127.0.0.1:8001/reports -H 'Content-Type: application/json' \\
        --data '{"capability":"summarize","arguments":{"title":"Weekly report"}}'

Change ``suffix`` in orchestrator.yaml and run it again to get another answer.
"""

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
