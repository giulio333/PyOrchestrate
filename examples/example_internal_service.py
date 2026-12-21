"""Call a Service between managed agents without the command interface.

Run with: uv run python examples/example_internal_service.py
"""

from time import monotonic, sleep

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    ServiceSpec,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.capabilities import capability


class ReportWorker(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait()

    @capability(description="Summarize a report")
    def summarize(self, title: str) -> str:
        return f"{title} summarized by {self.name}"


class ReportClient(BaseThreadAgent):
    def execute(self):
        super().execute()
        # The client only needs the Service name and the capability contract.
        result = self.call_service("reports", "summarize", {"title": "Weekly report"})
        print(result)


def main():
    orchestrator = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=2)
    )
    # Publish a stable name that resolves to the workload's ready replica.
    orchestrator.apply_service(ServiceSpec(name="reports", workload="report-workers"))
    orchestrator.start()
    try:
        orchestrator.apply(
            DeploymentSpec("report-workers", AgentTemplate(ReportWorker), 1)
        )
        deadline = monotonic() + 10
        while not orchestrator.workload("report-workers").ready:
            if monotonic() >= deadline:
                raise TimeoutError("Report worker did not become ready")
            sleep(0.01)

        orchestrator.apply(JobSpec("report-client", AgentTemplate(ReportClient)))
        deadline = monotonic() + 10
        while (result := orchestrator.workload("report-client").result) is None:
            if monotonic() >= deadline:
                raise TimeoutError("Report client did not finish")
            sleep(0.01)
        if result is not OutcomeKind.SUCCEEDED:
            raise RuntimeError(f"Report client ended with {result.value}")
    finally:
        orchestrator.shutdown()


if __name__ == "__main__":
    main()
