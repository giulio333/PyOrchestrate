"""Run workload integration scenarios in a fresh spawn-only interpreter."""

import json
import multiprocessing
import sys
from pathlib import Path

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
)
from PyOrchestrate.core.agent import BaseProcessAgent
from PyOrchestrate.core.attempt import OutcomeKind
from test.test_workload_lifecycle import wait_for


class SpawnWorker(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        values: list[int] = []
        output: Path
        gate: bool = False

    def execute(self):
        super().execute()
        record = [
            self.name,
            self.generation_id,
            self.config.values,
            multiprocessing.get_start_method(),
            str(self._attempt_key.instance_id),
        ]
        with self.config.output.open("a") as stream:
            stream.write(json.dumps(record) + "\n")
        if self.generation_id == 1 and self.config.values == [1]:
            self.config.values.append(99)
            raise RuntimeError("retry with fresh inputs")
        if self.config.gate:
            self.control_events.stop_event.wait(15)


def records(path):
    if path.exists():
        return [
            json.loads(line)
            for line in path.read_text().splitlines()
            if line.endswith("]")
        ]


def template(path, *, gate=False, inline=None):
    return AgentTemplate(
        SpawnWorker,
        SpawnWorker.Config(output=path, gate=gate, values=inline),
        config_refs=(
            {"values": ConfigMapRef("defaults", "values")} if inline is None else None
        ),
    )


def job_retry(engine, path, now):
    job = JobSpec("job", template(path), max_attempts=2)
    engine.apply_config_map(ConfigMapSpec("defaults", {"values": [1]}))
    engine.apply(job)
    wait_for(lambda: engine.workload("job").next_retry_delay is not None)
    engine.apply_config_map(ConfigMapSpec("defaults", {"values": [2]}))
    try:
        engine.apply(job)
    except ValueError as error:
        assert "Conflicting workload" in str(error)
    else:
        raise AssertionError("different resolved template accepted for Job")
    now[0] += 2
    engine._controller.wake()
    wait_for(lambda: engine.workload("job").result is OutcomeKind.SUCCEEDED)
    first, second = records(path)
    assert first[:4] == ["job", 1, [1], "spawn"]
    assert second[:4] == ["job", 2, [1], "spawn"]
    assert first[4] == second[4]
    repeated = engine.apply(JobSpec("job", template(path, inline=[1]), max_attempts=2))
    assert repeated.result is OutcomeKind.SUCCEEDED
    assert (
        repeated.spec_version,
        repeated.template_revision,
        repeated.attempts_started,
    ) == (1, 1, 2)
    assert repeated.instance_revisions == ()


def deployment_retry(engine, path, now):
    spec = DeploymentSpec("app", template(path, gate=True), 1)
    engine.apply_config_map(ConfigMapSpec("defaults", {"values": [1]}))
    engine.apply(spec)
    wait_for(lambda: engine.workload("app").next_retry_delay is not None)
    first_id = next(iter(engine._controller._states["app"].instances))
    engine.apply_config_map(ConfigMapSpec("defaults", {"values": [2]}))
    accepted = engine.apply(spec)
    assert (accepted.spec_version, accepted.template_revision) == (2, 2)
    assert [
        (item.revision, item.instances) for item in accepted.instance_revisions
    ] == [(1, 1)]
    now[0] += 2
    engine._controller.wake()
    wait_for(lambda: len(records(path) or []) == 2)
    assert next(iter(engine._controller._states["app"].instances)) == first_id
    assert engine.scale("app", 2).template_revision == 2
    observed = wait_for(
        lambda: (rows if len(rows := records(path) or []) == 3 else None)
    )
    assert observed[0] == ["app", 1, [1], "spawn", str(first_id)]
    assert observed[1] == ["app", 2, [1], "spawn", str(first_id)]
    assert observed[2][0] != "app"
    assert observed[2][1:4] == [1, [2], "spawn"]
    assert observed[2][4] != str(first_id)
    assert len(engine._controller._states["app"].instances) == 2
    engine.scale("app", 0)


def main(scenario, directory):
    multiprocessing.set_start_method("spawn")
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=2)
    )
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    engine.start()
    try:
        {"job_retry": job_retry, "deployment_retry": deployment_retry}[scenario](
            engine, Path(directory) / "attempts", now
        )
    finally:
        engine.shutdown()


if __name__ == "__main__":
    from test.workload_spawn_runner import main

    main(*sys.argv[1:])
