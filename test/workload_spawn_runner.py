"""Run workload integration scenarios in a fresh spawn-only interpreter."""

from dataclasses import dataclass
import json
import multiprocessing
import sys
from pathlib import Path
from types import MappingProxyType

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
)
from PyOrchestrate.core.agent import BaseProcessAgent, PoolProcessAgent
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
    # The same Job: the open run keeps the values it started with.
    assert engine.apply(job).spec_version == 1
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
    ) == (2, 1, 2)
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


@dataclass(frozen=True)
class SpawnState:
    pending: int


class SpawnReporter(BaseProcessAgent):
    def execute(self):
        super().execute()
        self.report_state(SpawnState(1))
        self.control_events.stop_event.wait(15)


def reported_state(engine, path, now):
    engine.apply(DeploymentSpec("queue", AgentTemplate(SpawnReporter), 1))
    (state,) = wait_for(lambda: engine.reported_state("queue"))
    assert dict(state.values) == {"pending": 1}


class SpawnPool(PoolProcessAgent):
    class Config(PoolProcessAgent.Config):
        config_maps = (ConfigMapSpec("defaults", MappingProxyType({"values": [3]})),)
        execution_interval = 0.01
        closed_marker: Path

    def on_close(self):
        super().on_close()
        assert self.orchestrator._controller.closed.is_set()
        assert not self.orchestrator.message_router.is_running()
        self.config.closed_marker.touch()


def pool_maps(engine, path, now):
    engine.apply_config_map(ConfigMapSpec("defaults", {"values": [10]}))
    inner_engine = Orchestrator.Config(enable_command_interface=False, max_workers=1)
    outcomes = [
        ("class-default", {}, [3], OutcomeKind.SUCCEEDED),
        (
            "constructor",
            {
                "config_maps": (
                    ConfigMapSpec("defaults", MappingProxyType({"values": [4]})),
                )
            },
            [4],
            OutcomeKind.SUCCEEDED,
        ),
        (
            "invalid",
            {
                "config_maps": (
                    ConfigMapSpec("defaults", {"values": [3]}),
                    ConfigMapSpec("bad", {"invalid key ": 0}),
                )
            },
            None,
            OutcomeKind.FAILED,
        ),
    ]
    for name, options, value, expected in outcomes:
        output = path.with_name(name)
        closed = path.with_name(f"{name}-closed")
        children = [JobSpec(child, template(output)) for child in ("first", "second")]
        config = SpawnPool.Config(
            workloads=children,
            orchestrator_config=inner_engine,
            closed_marker=closed,
            **options,
        )
        engine.apply(JobSpec(name, AgentTemplate(SpawnPool, config)))
        # Three processes start one after the other: slow on a busy computer.
        snapshot = wait_for(
            lambda: engine.workload(name) if engine.workload(name).result else None,
            timeout=20,
        )
        assert snapshot.result is expected, snapshot
        assert closed.exists()
        if value is None:
            assert not output.exists()
        else:
            assert [row[:4] for row in records(output)] == [
                ["first", 1, value, "spawn"],
                ["second", 1, value, "spawn"],
            ]

    engine.apply(JobSpec("parent", template(path)))
    wait_for(lambda: engine.workload("parent").result is OutcomeKind.SUCCEEDED)
    assert records(path)[0][:4] == ["parent", 1, [10], "spawn"]
    assert engine.config_map("defaults").version == 1


def main(scenario, directory):
    multiprocessing.set_start_method("spawn")
    engine = Orchestrator(
        Orchestrator.Config(enable_command_interface=False, max_workers=2)
    )
    now = [100.0]
    engine._controller._clock = lambda: now[0]
    engine.start()
    try:
        {
            "job_retry": job_retry,
            "deployment_retry": deployment_retry,
            "pool_maps": pool_maps,
            "reported_state": reported_state,
        }[scenario](engine, Path(directory) / "attempts", now)
    finally:
        engine.shutdown()


if __name__ == "__main__":
    from test.workload_spawn_runner import main as run_scenario

    run_scenario(*sys.argv[1:])
