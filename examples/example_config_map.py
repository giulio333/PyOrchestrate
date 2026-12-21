"""Run a finite process Job with a typed ConfigMap binding."""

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

    config: Config

    def execute(self) -> None:
        super().execute()
        print(f"Generating a report for {self.config.batch_size} records")


def main() -> None:
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        engine.apply_config_map(ConfigMapSpec("defaults", {"batch": 4}))
        template = AgentTemplate(
            Report, config_refs={"batch_size": ConfigMapRef("defaults", "batch")}
        )
        engine.apply(JobSpec("report", template))
        engine.join()
        assert engine.workload("report").result is OutcomeKind.SUCCEEDED
    finally:
        engine.shutdown()


if __name__ == "__main__":
    multiprocessing.set_start_method("spawn")
    main()
