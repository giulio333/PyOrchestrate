"""``dependsOn`` in a manifest: compiled, applied to an orchestrator and read back."""

from collections.abc import Callable, Iterator
from copy import deepcopy
from typing import Any

import pytest

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, RunMode, ServiceSpec
from PyOrchestrate.agent import BaseThreadAgent, capability
from PyOrchestrate.manifest.compiler import compile_manifest
from PyOrchestrate.manifest.runtime import ManifestRuntime, runtime_of
from PyOrchestrate.manifest.yaml_loader import ManifestError
from test.test_workload_lifecycle import Finite, wait_for


class Server(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Answers.")
    def ping(self) -> str:
        return "pong"


class Client(Server):
    """It needs an answer to become ready."""

    def setup(self) -> None:
        super().setup()
        self.call_service("db", "ping", {})


AGENTS: dict[str, Any] = {"Server": Server, "Client": Client, "Finite": Finite}


def document(**depends_on: list[str]) -> dict[str, Any]:
    """Two Deployments and a Job, with what each of them waits for."""
    entries: dict[str, Any] = {
        "api": {"agent": "Server", "replicas": 1},
        "db": {"agent": "Server", "replicas": 1},
        "job": {"agent": "Finite", "maxAttempts": 1, "start": "auto"},
    }
    for name, names in depends_on.items():
        entries[name]["dependsOn"] = names
    job = entries.pop("job")
    return {"version": 1, "deployments": entries, "jobs": {"job": job}}


def details(runtime: ManifestRuntime, wanted: dict[str, Any]) -> list[tuple[str, ...]]:
    changes = runtime.apply(wanted).changes
    return [(item.kind, item.name, item.action, item.detail) for item in changes]


@pytest.fixture
def start() -> Iterator[Callable[[], Orchestrator]]:
    engines = []

    def start() -> Orchestrator:
        engine = Orchestrator(
            Orchestrator.Config(
                run_mode=RunMode.DAEMON, enable_command_interface=False, max_workers=5
            )
        )
        engines.append(engine)
        engine.start()
        return engine

    yield start
    for engine in engines:
        engine.shutdown()


@pytest.fixture
def runtime(start) -> ManifestRuntime:
    """Every agent class is known, and nothing runs yet."""
    engine = start()
    engine.manifest_runtime = ManifestRuntime(
        engine, compile_manifest(document(), AGENTS), AGENTS
    )
    return engine.manifest_runtime


def test_compiles_to_the_specs():
    found = compile_manifest(
        document(api=["db", "job", "db"], db=[], job=["db"]), AGENTS
    )

    assert {spec.name: spec.depends_on for spec in found.deployments} == {
        "api": ("db", "job"),
        "db": (),
    }
    assert found.jobs[0].depends_on == ("db",)


@pytest.mark.parametrize(
    "depends_on, message",
    [
        ({"api": ["bd"]}, "deployments.api.dependsOn: unknown workload 'bd'"),
        ({"job": ["bd"]}, "jobs.job.dependsOn: unknown workload 'bd'"),
        ({"api": "db"}, "deployments.api.dependsOn: must be a list"),
        ({"api": [1]}, "deployments.api.dependsOn: "),
        ({"db": ["db"]}, "depends_on forms a cycle: db -> db"),
        (
            {"api": ["db"], "db": ["job"], "job": ["api"]},
            "depends_on forms a cycle: api -> db -> job -> api",
        ),
    ],
)
def test_refuses_what_can_never_start(depends_on, message):
    with pytest.raises(ManifestError) as refused:
        compile_manifest(document(**depends_on), AGENTS)
    assert message in str(refused.value)


def test_applies_edits_and_reads_them_back(runtime):
    wanted = document(api=["db", "job"])
    runtime.apply(wanted)
    engine = runtime.orchestrator
    wait_for(lambda: engine.workload("api").ready)
    assert runtime.describe()["document"]["deployments"] == wanted["deployments"]
    assert runtime.apply(wanted).changes == ()

    edited = document(job=["db"])
    assert details(runtime, edited) == [
        ("deployment", "api", "update", "depends on nothing"),
        ("job", "job", "update", "depends on db"),
    ]

    assert engine.workload("api").depends_on == ()
    assert engine.workload("api").instance_revisions[0].revision == 1
    read = runtime.describe()["document"]
    assert (read["deployments"], read["jobs"]) == (
        edited["deployments"],
        edited["jobs"],
    )


def test_a_dependency_can_be_turned_around(runtime):
    runtime.apply(document(api=["db"], db=["job"]))
    # One at a time, in the order of the document, these pass through a cycle.
    runtime.apply(document(job=["db"], db=["api"]))

    now = {item.name: item.depends_on for item in runtime.orchestrator.workloads()}
    assert now == {"api": (), "db": ("api",), "job": ("db",)}


def test_a_new_service_is_there_when_who_needs_it_starts(runtime):
    wanted = document(api=["db"])
    wanted["deployments"]["api"]["agent"] = "Client"
    wanted["services"] = {"db": {"workload": "db"}}

    kinds = [item.kind for item in runtime.apply(wanted).changes]

    assert kinds == ["service", "deployment", "deployment", "job"]
    engine = runtime.orchestrator
    wait_for(lambda: engine.workload("api").ready)
    assert engine.workload("api").attempts_started == 1


def test_what_code_declared_is_read_and_kept(start):
    engine = start()
    engine.apply(JobSpec("migrate", Finite))
    engine.apply(DeploymentSpec("db", Server, 1, depends_on=["migrate"]))
    engine.apply(DeploymentSpec("api", Server, 1, depends_on=["db"]))
    engine.apply_service(ServiceSpec("db", "db"))
    runtime = runtime_of(engine)

    read = deepcopy(runtime.describe()["document"])

    # The document leaves out a Job that only code applied, but can depend on it.
    assert "jobs" not in read or "migrate" not in read["jobs"]
    assert read["deployments"]["db"]["dependsOn"] == ["migrate"]
    read["deployments"]["api"]["replicas"] = 2
    runtime.apply(read)
    assert engine.workload("api").depends_on == ("db",)
    assert engine.workload("db").depends_on == ("migrate",)
