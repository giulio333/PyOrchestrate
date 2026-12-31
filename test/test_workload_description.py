"""What a workload is for, from its author to whoever reads it, over real engines."""

import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from PyOrchestrate import (
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
    ServiceSpec,
    WorkloadSpec,
)
from PyOrchestrate._cli_screen import plain_text
from PyOrchestrate._cli_tables import workload_fields
from PyOrchestrate.agent import BaseThreadAgent, capability
from PyOrchestrate.client import request
from PyOrchestrate.manifest.compiler import compile_manifest
from PyOrchestrate.manifest.runtime import ManifestRuntime
from PyOrchestrate.manifest.yaml_loader import ManifestError
from test.test_workload_lifecycle import Finite, wait_for

NORTH = "Reads the sensors of the north building."
SOUTH = "Reads the sensors of the south building."


class Sensor(BaseThreadAgent):
    def execute(self) -> None:
        self.control_events.stop_event.wait(30)

    @capability(description="Return the last temperature.")
    def temperature(self) -> float:
        return 20.5


AGENTS: dict[str, Any] = {"Sensor": Sensor, "Finite": Finite}

Start = Callable[..., Orchestrator]


@pytest.fixture
def start() -> Iterator[Start]:
    engines = []

    def start(address: str | None = None) -> Orchestrator:
        config = Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=address is not None,
            max_workers=4,
        )
        if address is not None:
            config.command_zmq_address = address
        engine = Orchestrator(config)
        engines.append(engine)
        engine.start()
        return engine

    yield start
    for engine in engines:
        engine.shutdown()


@pytest.mark.parametrize("spec", [DeploymentSpec, JobSpec])
def test_a_workload_tells_what_it_is_for(start, spec):
    engine = start()
    engine.apply(spec("north", Finite, description=f"  {NORTH}\n"))
    engine.apply(spec("south", Finite))

    assert engine.workload("north").description == NORTH
    assert engine.workload("south").description is None


@pytest.mark.parametrize("description", ["", " \n", 3, ["north"]])
def test_refuses_what_is_no_description(start, description):
    with pytest.raises(ValueError, match="description must be a nonempty text"):
        start().apply(DeploymentSpec("north", Sensor, description=description))


def test_a_new_description_restarts_nothing(start):
    engine = start()
    engine.apply(DeploymentSpec("north", Sensor))
    before = wait_for(lambda: (now := engine.workload("north")).ready and now)
    generation = engine.generation

    after = engine.apply(DeploymentSpec("north", Sensor, description=NORTH))
    engine.scale("north", 2)

    assert engine.workload("north").description == NORTH
    assert after.template_revision == before.template_revision
    assert after.spec_version == before.spec_version + 1
    assert after.ready == 1 and after.attempts_started == 1
    assert engine.generation == generation + 2


def test_a_new_description_is_no_other_definition_of_a_job(start):
    engine = start()
    engine.apply(JobSpec("report", Finite))
    wait_for(lambda: engine.workload("report").result)

    edited = engine.apply(JobSpec("report", Finite, description="Sends the report."))

    assert edited.description == "Sends the report."
    assert not edited.edited_since_run and edited.runs_started == 1
    assert engine.run_job("report").description == "Sends the report."


def document(**descriptions: str) -> dict[str, Any]:
    entries: dict[str, Any] = {
        "north": {"agent": "Sensor", "replicas": 1},
        "report": {"agent": "Finite", "maxAttempts": 1, "start": "auto"},
    }
    for name, text in descriptions.items():
        entries[name]["description"] = text
    report = entries.pop("report")
    return {"version": 1, "deployments": entries, "jobs": {"report": report}}


def test_a_manifest_applies_it_and_reads_it_back(start):
    engine = start()
    runtime = ManifestRuntime(engine, compile_manifest(document(), AGENTS), AGENTS)
    runtime.apply(document())
    wait_for(lambda: engine.workload("north").ready)
    wait_for(lambda: engine.workload("report").result)

    def changes(wanted: dict[str, Any]) -> list[tuple[str, ...]]:
        found = runtime.apply(wanted).changes
        return [(item.name, item.action, item.detail) for item in found]

    # A block of YAML ends with a newline, which is no change the next time.
    wanted = document(north=f"{NORTH}\n", report="Sends the report.")
    assert changes(wanted) == [
        ("north", "update", "description changed"),
        ("report", "update", "description changed"),
    ]
    assert changes(wanted) == []
    read = runtime.describe()["document"]
    assert isinstance(read, dict)
    assert read["deployments"]["north"]["description"] == NORTH
    assert read["jobs"]["report"]["description"] == "Sends the report."

    assert changes(document(north=NORTH)) == [
        ("report", "update", "description removed")
    ]
    assert engine.workload("report").description is None
    assert engine.workload("north").attempts_started == 1
    assert engine.workload("report").runs_started == 1


@pytest.mark.parametrize(
    "name, text, message",
    [
        ("north", " ", "deployments.north.description: must not be empty"),
        ("report", "", "jobs.report.description: must not be empty"),
        ("north", 3, "deployments.north.description: must be a string"),
    ],
)
def test_a_manifest_refuses_what_is_no_description(name, text, message):
    with pytest.raises(ManifestError, match=message):
        compile_manifest(document(**{name: text}), AGENTS)


def test_whoever_asks_the_orchestrator_reads_it(start, address):
    pytest.importorskip("mcp")
    from PyOrchestrate.mcp_server import create_server

    engine = start(address)
    specs: list[WorkloadSpec] = [
        DeploymentSpec("north", Sensor, description=NORTH),
        DeploymentSpec("south", Sensor, description=SOUTH),
        DeploymentSpec("spare", Sensor),
    ]
    for spec in specs:
        engine.apply_service(ServiceSpec(spec.name, spec.name))
        engine.apply(spec)
    wait_for(lambda: all(item.ready for item in engine.workloads()))

    answer = request(address, "list_workloads", sender="test", timeout=5)
    listed = answer["data"]["workloads"]
    assert [item["description"] for item in listed] == [NORTH, SOUTH, None]
    assert f"Description  {NORTH}" in plain_text(workload_fields(listed[0]))
    assert "Description" not in plain_text(workload_fields(listed[2]))

    # The three have the same capability: only this tells a model which one to call.
    tools = {
        tool.name: tool.description
        for tool in asyncio.run(create_server(address).list_tools())
    }
    about = "Return the last temperature."
    assert tools["north__temperature"] == f"{about}\n\nService north: {NORTH}"
    assert tools["south__temperature"] == f"{about}\n\nService south: {SOUTH}"
    assert tools["spare__temperature"] == about
