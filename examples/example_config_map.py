"""Run a finite process Job with two typed ConfigMap bindings."""

import multiprocessing

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    JobSpec,
    Orchestrator,
)
from PyOrchestrate.core.agent import BaseProcessAgent
from PyOrchestrate.core.attempt import OutcomeKind


class Report(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        batch_size: int = 1
        report_title: str = "Untitled report"

    config: Config

    def execute(self) -> None:
        super().execute()
        print(
            f"Generating '{self.config.report_title}' for {self.config.batch_size} records"
        )


def main() -> None:
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        report_settings = ConfigMapSpec(
            name="report-settings",  # The name used by workload references.
            data={
                "batch": 4,
                "title": "Daily summary",
            },
        )

        # Publish the map before applying a Job that uses it.
        engine.apply_config_map(report_settings)

        batch_ref = ConfigMapRef(
            name="report-settings",  # Which map to read.
            key="batch",  # Which value to read from it.
        )
        title_ref = ConfigMapRef(
            name="report-settings",
            key="title",
        )

        template = AgentTemplate(
            agent_class=Report,
            # Bind two typed fields to separate keys in the same map.
            config_refs={
                "batch_size": batch_ref,
                "report_title": title_ref,
            },
        )

        # Applying the Job resolves and validates the binding before launch.
        engine.apply(JobSpec(name="report", template=template))

        # Wait for the finite Job to finish and the engine to stop.
        engine.join()
        assert engine.workload("report").result is OutcomeKind.SUCCEEDED
    finally:
        engine.shutdown()


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
