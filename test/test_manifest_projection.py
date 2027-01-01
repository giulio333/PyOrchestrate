"""The manifest of an orchestrator started from code, read and applied back."""

from collections.abc import Callable, Iterator
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from PyOrchestrate import (
    AgentTemplate,
    ConfigMapRef,
    ConfigMapSpec,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    RunMode,
)
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.base.utilities import LoggerConfig
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.capabilities.service import ServiceSpec
from PyOrchestrate.core.permissions import CLIENTS, ClientPermissions
from PyOrchestrate.core.utilities.command_handler import (
    CommandHandler,
    CommandPermissions,
)
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.spec import prepare_spec
from PyOrchestrate.manifest.compiler import CommandsConfig, compile_manifest
from PyOrchestrate.manifest.projection import commands_of
from PyOrchestrate.manifest.runtime import (
    Change,
    ManifestConflict,
    ManifestRuntime,
    runtime_of,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.submitting import free_port
from test.test_workload_lifecycle import wait_for

Y_TEXT = json.dumps(str(Path("/y")))
"""How `Path("/y")` is described: on Windows its slash is another."""

TOKEN = "MANIFEST_TEST_TOKEN"


class Worker(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        label: str = "default-secret"
        ratio: float = 1.0
        path: Path = Path("/x")
        loose = 3
        handler: object = None

    config: Config

    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Read")
    def read(self) -> str:
        return self.config.label

    @capability(description="Act", side_effects=True)
    def act(self) -> str:
        return ""


class Other(Worker):
    pass


class Required(Worker):
    class Config(BaseThreadAgent.Config):
        host: str
        token: str

        def __init__(self, host, token="default-secret", **kwargs):
            super().__init__(**kwargs)
            self.host = host
            self.token = token


def namesake(module: str) -> type[Worker]:
    return type("Same", (Worker,), {"__module__": module, "__qualname__": "Same"})


def route(service="app", *, name="read", effects=False, **address) -> RouteSpec:
    allowed = (name,) if effects else ()
    return RouteSpec(
        service=service,
        capabilities=(name,),
        side_effect_capabilities=allowed,
        **address,
    )


PLAIN = route(path="/app")
CODE_ROUTES = (
    route(hostname="app.localhost"),
    route(path="/act", name="act", effects=True),
    # Listed, but every call to it is refused: a manifest would reject it.
    route(path="/refused", name="act"),
    route("missing", path="/missing"),
    route("to-job", path="/job"),
)


@pytest.fixture
def port() -> int:
    return free_port()


@pytest.fixture
def start(monkeypatch) -> Iterator[Callable[..., Orchestrator]]:
    monkeypatch.setenv(TOKEN, "t" * 40)
    engines = []

    def start(*routes: RouteSpec, **config) -> Orchestrator:
        gateway = None
        if routes:
            gateway = GatewayConfig(port=0, routes=routes, auth_token_env=TOKEN)
        settings = {
            "run_mode": RunMode.DAEMON,
            "enable_command_interface": False,
            "max_workers": 4,
            "gateway": gateway,
            **config,
        }
        engine = Orchestrator(Orchestrator.Config(**settings))
        engines.append(engine)
        engine.start()
        return engine

    yield start
    for engine in engines:
        assert engine.shutdown() == []


def deploy(
    engine, name="app", replicas=1, agent=Worker, refs=None, plugin=None, **config
):
    settings = agent.Config(**config) if config else None
    template = AgentTemplate(agent, settings, plugin, refs)
    engine.apply(DeploymentSpec(name, template, replicas))


def with_reference(engine, **config):
    engine.apply_config_map(ConfigMapSpec("shared", {"text": "one"}))
    deploy(engine, refs={"label": ConfigMapRef("shared", "text")}, **config)


def nothing(engine):
    pass


def only_a_job(engine):
    engine.apply(JobSpec("job", AgentTemplate(Worker)))


def scaled_over_the_capacity(engine):
    deploy(engine)
    engine.scale("app", 9)


def reference_and_value_for_one_field(engine):
    with_reference(engine, label="hidden")


def config_map_removed(engine):
    with_reference(engine)
    engine.remove_config_map("shared")


def config_map_of_another_type(engine):
    with_reference(engine)
    engine.apply_config_map(ConfigMapSpec("shared", {"text": 3}))


def set_in_code(engine):
    deploy(
        engine, path=Path("/y"), ratio=5, loose=4, label="own", plugin=Worker.Plugin()
    )


def required_arguments(engine):
    deploy(engine, agent=Required, host="somewhere")


def two_classes_with_one_name(engine):
    second = namesake("second")
    deploy(engine, "one", agent=namesake("first"))
    deploy(engine, "two", agent=second)
    deploy(engine, "three", agent=second)
    deploy(engine, "four", agent=namesake("second"), replicas=0)


def services_of_every_kind(engine):
    set_in_code(engine)
    only_a_job(engine)
    for name, workload in (("app", "app"), ("to-job", "job"), ("missing", "none")):
        engine.apply_service(ServiceSpec(name, workload))


def manage(engine, refs=None, plugin=None, start="manual", **config):
    """Define a Job as a manifest does."""
    settings = Worker.Config(**config) if config else None
    spec = JobSpec("own", AgentTemplate(Worker, settings, plugin, refs), start=start)
    maps = {n: item.prepared for n, item in engine.resources().config_maps.items()}
    engine._accept(prepare_spec(spec, config_maps=maps), managed=True)


def job_with_reference(engine):
    engine.apply_config_map(ConfigMapSpec("shared", {"text": "one"}))
    manage(engine, {"label": ConfigMapRef("shared", "text")}, ratio=2.0)


def job_with_new_values(engine):
    job_with_reference(engine)
    engine.apply_config_map(ConfigMapSpec("shared", {"text": "two"}))


def job_without_its_config_map(engine):
    job_with_reference(engine)
    engine.remove_config_map("shared")


def job_with_a_value_of_another_type(engine):
    job_with_reference(engine)
    engine.apply_config_map(ConfigMapSpec("shared", {"text": 3}))


def job_set_in_code(engine):
    deploy(engine)
    manage(engine, None, Worker.Plugin(), path=Path("/y"), ratio=5, label="own")


def job_that_was_cancelled(engine):
    manage(engine, start="auto")
    engine.cancel("own")
    wait_for(lambda: engine.workload("own").result is not None)


SCENARIOS = [
    (job_with_reference, ()),
    (job_with_new_values, ()),
    (job_without_its_config_map, ()),
    (job_with_a_value_of_another_type, ()),
    (job_set_in_code, ()),
    (job_that_was_cancelled, ()),
    (nothing, ()),
    (only_a_job, ()),
    (scaled_over_the_capacity, ()),
    (reference_and_value_for_one_field, ()),
    (config_map_removed, ()),
    (config_map_of_another_type, ()),
    (set_in_code, ()),
    (required_arguments, ()),
    (two_classes_with_one_name, ()),
    (services_of_every_kind, ()),
    (services_of_every_kind, CODE_ROUTES),
    (services_of_every_kind, (PLAIN, *CODE_ROUTES)),
]


@pytest.mark.parametrize("build, routes", SCENARIOS)
def test_an_unchanged_document_changes_nothing(start, build, routes):
    engine = start(*routes)
    build(engine)
    before = engine.resources()
    described = json.loads(json.dumps(runtime_of(engine).describe()))
    assert "default-secret" not in json.dumps(described)
    result = runtime_of(engine).apply(described["document"], prune=True)
    assert (result.changes, result.generation) == ((), before.generation)
    assert engine.resources() == before


def document_of(engine):
    return runtime_of(engine).describe()["document"]


def code_only(engine):
    items = runtime_of(engine).describe()["code_only"]
    return {tuple(item["path"]): item["text"] for item in items}


def test_code_only_parts_are_listed_and_survive_a_change(start):
    engine = start(PLAIN, *CODE_ROUTES, min_ready_time=0.5)
    services_of_every_kind(engine)
    expected = {
        ("deployments", "app", "config", "path"): Y_TEXT,
        ("deployments", "app", "config", "ratio"): "5",
        ("deployments", "app", "config", "loose"): "4",
        ("deployments", "app", "plugin"): None,
        ("services", "to-job"): "job",
        ("services", "missing"): "none",
        ("gateway", "routes", "app.localhost"): "app",
        ("gateway", "routes", "/act"): "app",
        ("gateway", "routes", "/refused"): "app",
        ("gateway", "routes", "/missing"): "missing",
        ("gateway", "routes", "/job"): "to-job",
        ("gateway", "auth_token_env"): None,
        ("orchestrator", "min_ready_time"): None,
    }
    assert code_only(engine) == expected
    document = document_of(engine)
    assert document["deployments"]["app"] == {
        "agent": "Worker",
        "replicas": 1,
        "config": {"label": "own"},
    }
    document["deployments"]["app"]["replicas"] = 2
    document["gateway"]["routes"] = [
        {"path": "/new", "service": "app", "capabilities": ["read"]}
    ]
    result = runtime_of(engine).apply(document, prune=True)
    assert [(item.kind, item.name, item.action) for item in result.changes] == [
        ("deployment", "app", "update"),
        ("route", "/new", "create"),
        ("route", "/app", "delete"),
    ]
    assert code_only(engine) == expected
    assert set(engine.resources().routes) == {*CODE_ROUTES, route(path="/new")}
    assert engine.workload("app").template_revision == 1


def test_a_value_replaces_a_setting_made_in_code(start):
    engine = start()
    set_in_code(engine)
    document = document_of(engine)
    document["deployments"]["app"]["config"]["ratio"] = 2.5
    result = runtime_of(engine).apply(document)
    assert [item.action for item in result.changes] == ["rollout"]
    assert document_of(engine) == document
    assert ("deployments", "app", "config", "ratio") not in code_only(engine)
    resolved = engine.resources().deployments["app"].resolved
    assert (resolved.path, resolved.ratio, resolved.loose) == (Path("/y"), 2.5, 4)


def test_changing_the_agent_would_lose_code_settings(start):
    engine = start()
    deploy(engine, "spare", agent=Other)
    deploy(engine, "plain")
    set_in_code(engine)
    before = engine.resources()
    document = document_of(engine)
    document["deployments"]["app"]["agent"] = "Other"
    with pytest.raises(ManifestConflict, match="settings made in code"):
        runtime_of(engine).apply(document)
    assert engine.resources() == before

    document = document_of(engine)
    document["deployments"]["plain"]["agent"] = "Other"
    result = runtime_of(engine).apply(document)
    assert result.changes == (
        Change("deployment", "plain", "rollout", "agent changed"),
    )


@pytest.mark.parametrize("build", [config_map_removed, config_map_of_another_type])
def test_a_lost_reference_becomes_a_value_when_the_deployment_changes(start, build):
    engine = start()
    build(engine)
    assert code_only(engine) == {("deployments", "app", "config", "label"): '"one"'}
    document = document_of(engine)
    document["deployments"]["app"]["replicas"] = 2
    result = runtime_of(engine).apply(document)
    assert [item.detail for item in result.changes] == ["replicas 1 -> 2"]
    assert document_of(engine)["deployments"]["app"]["config"] == {"label": "one"}
    assert code_only(engine) == {}


def test_a_config_with_required_arguments_takes_no_values(start):
    engine = start()
    required_arguments(engine)
    assert code_only(engine) == {
        ("deployments", "app", "config"): None,
        ("deployments", "app", "config", "host"): None,
        ("deployments", "app", "config", "token"): None,
    }
    assert runtime_of(engine).describe()["agents"]["Required"]["config"] == {}
    document = document_of(engine)
    document["deployments"]["app"]["config"] = {"host": "sentinel-value"}
    with pytest.raises(ManifestError, match="can only be set in code") as error:
        runtime_of(engine).apply(document)
    assert "sentinel-value" not in str(error.value)
    document = document_of(engine)
    document["deployments"]["app"]["replicas"] = 2
    assert len(runtime_of(engine).apply(document).changes) == 1
    assert engine.resources().deployments["app"].resolved.host == "somewhere"


def test_a_removed_deployment_can_be_restored(start):
    engine = start()
    deploy(engine, label="own")
    document = document_of(engine)
    runtime_of(engine).apply(
        {**document, "deployments": {"next": {"agent": "Worker", "replicas": 1}}},
        prune=True,
    )
    engine.remove("next")
    wait_for(lambda: engine.workloads() == ())
    runtime_of(engine).apply(document)
    assert document_of(engine) == document


def test_a_gateway_with_only_code_routes(start):
    engine = start(CODE_ROUTES[0])
    deploy(engine)
    engine.apply_service(ServiceSpec("app", "app"))
    document = document_of(engine)
    assert "gateway" not in document
    routes = [{"path": "/new", "service": "app", "capabilities": ["read"]}]
    with pytest.raises(ManifestConflict, match="restart: gateway.port"):
        runtime_of(engine).apply(
            {**document, "gateway": {"port": 8123, "routes": routes}}
        )
    runtime_of(engine).apply({**document, "gateway": {"port": 0, "routes": routes}})
    assert engine.resources().routes == (CODE_ROUTES[0], route(path="/new"))
    # Leaving the section out again removes only what a manifest can express.
    runtime_of(engine).apply(document, prune=True)
    assert engine.resources().routes == (CODE_ROUTES[0],)


def test_a_gateway_without_routes_is_told_from_none(start, port):
    assert runtime_of(start()).describe()["gateway"] is None
    engine = start(gateway=GatewayConfig(routes=(), port=port))
    deploy(engine)
    engine.apply_service(ServiceSpec("app", "app"))
    described = runtime_of(engine).describe()
    assert "gateway" not in described["document"]
    assert described["gateway"] == {"port": port}
    address = engine.gateway_address
    routes = [{"path": "/new", "service": "app", "capabilities": ["read"]}]
    gateway = {**described["gateway"], "routes": routes}
    runtime_of(engine).apply({**described["document"], "gateway": gateway})
    assert engine.resources().routes == (route(path="/new"),)
    assert engine.gateway_address == address
    engine.shutdown()
    assert runtime_of(engine).describe()["gateway"] is None


def test_the_port_of_a_gateway_is_the_one_a_manifest_repeats(start):
    """Port 0 asks for any free one: the port it got would be a change."""
    engine = start(gateway=GatewayConfig(routes=(), port=0))
    assert engine.gateway_address[1] != 0
    assert runtime_of(engine).describe()["gateway"] == {"port": 0}


def test_drift_is_a_change(start):
    engine = start()
    with_reference(engine)
    wait_for(lambda: engine.workload("app").ready == 1)
    engine.apply_config_map(ConfigMapSpec("shared", {"text": "two"}))
    result = runtime_of(engine).apply(document_of(engine), dry_run=True)
    assert result.changes == (Change("deployment", "app", "rollout", "config changed"),)

    deploy(engine, label="three")
    outdated = Change("deployment", "app", "rollout", "replicas on an older revision")
    document = document_of(engine)
    assert runtime_of(engine).apply(document).changes == (outdated,)
    assert runtime_of(engine).apply(document).changes == ()
    wait_for(lambda: engine.workload("app").instance_revisions[0].revision == 2)


def test_limits_already_broken_do_not_block_other_edits(start):
    engine = start()
    scaled_over_the_capacity(engine)
    document = document_of(engine)
    document["configMaps"] = {"new": {"key": 1}}
    assert len(runtime_of(engine).apply(document).changes) == 1
    document["deployments"]["app"]["replicas"] = 10
    with pytest.raises(ManifestError, match="10 replicas"):
        runtime_of(engine).apply(document)
    document["deployments"] = {}
    with pytest.raises(ManifestError, match="at least one Deployment"):
        runtime_of(engine).apply(document, prune=True)


def test_a_deployment_cannot_take_the_name_of_a_job(start):
    engine = start()
    only_a_job(engine)
    deploy(engine)
    document = document_of(engine)
    document["configMaps"] = {"new": {"key": 1}}
    document["deployments"]["job"] = {"agent": "Worker", "replicas": 1}
    with pytest.raises(ManifestConflict, match="a Job has this name"):
        runtime_of(engine).apply(document)
    assert engine.resources().config_maps == {}


def test_a_route_set_in_code_is_replaced_only_when_named(start):
    engine = start(PLAIN, route(path="/act", name="act", effects=True))
    deploy(engine)
    engine.apply_service(ServiceSpec("app", "app"))
    document = document_of(engine)
    document["gateway"]["routes"].append(
        {"path": "/act", "service": "app", "capabilities": ["read"]}
    )
    result = runtime_of(engine).apply(document)
    assert result.changes == (
        Change("route", "/act", "update", "capabilities changed"),
    )
    assert engine.resources().routes == (PLAIN, route(path="/act"))


def test_agent_names_are_told_apart(start):
    engine = start()
    two_classes_with_one_name(engine)
    names = {
        name: item["agent"] for name, item in document_of(engine)["deployments"].items()
    }
    assert names == {
        "one": "first.Same",
        "two": "second.Same",
        "three": "second.Same",
        "four": "second.Same#2",
    }


@pytest.mark.parametrize(
    "allowed, address, expected",
    [
        (None, "tcp://127.0.0.1:5555", CommandsConfig(5555, "development")),
        ("production", "tcp://127.0.0.1:7000", CommandsConfig(7000, "production")),
        (
            CommandPermissions.MONITORING,
            "tcp://127.0.0.1:5555",
            CommandsConfig(5555, "monitoring"),
        ),
        ({"ps"}, "tcp://127.0.0.1:5555", None),
        (
            {"cli": "production", "mcp": "Monitoring"},
            "tcp://127.0.0.1:5555",
            CommandsConfig(5555, {"cli": "production", "mcp": "monitoring"}),
        ),
        (
            {"cli": "production", "mcp": CommandPermissions.MONITORING},
            "tcp://127.0.0.1:5555",
            CommandsConfig(5555, {"cli": "production", "mcp": "monitoring"}),
        ),
        ({"mcp": {"ps"}}, "tcp://127.0.0.1:5555", None),
        (None, "tcp://*:5555", None),
        (None, "ipc:///tmp/socket", None),
    ],
)
def test_commands_come_from_the_configuration(allowed, address, expected):
    config = Orchestrator.Config(allowed_commands=allowed, command_zmq_address=address)
    assert commands_of(config) == expected


@pytest.mark.parametrize(
    "allowed",
    [None, "production", {"console": "production"}, {"cli": "monitoring"}],
)
def test_exported_commands_leave_the_same_permissions(allowed):
    exported = commands_of(Orchestrator.Config(allowed_commands=allowed))
    before, after = ClientPermissions(allowed), ClientPermissions(
        exported.permissions()
    )
    assert [before.of(name) for name in CLIENTS] == [after.of(name) for name in CLIENTS]


def test_commands_by_client_are_exported_and_need_a_restart_to_change(start, port):
    engine = start(
        enable_command_interface=True,
        command_zmq_address=f"tcp://127.0.0.1:{port}",
        allowed_commands={"console": "development"},
    )
    deploy(engine)
    document = document_of(engine)
    allow = {"cli": "development", "console": "development"}
    assert document["orchestrator"]["commands"] == {"port": port, "allow": allow}
    assert runtime_of(engine).apply(document).changes == ()
    document["orchestrator"]["commands"]["allow"] = "development"
    with pytest.raises(ManifestConflict, match="restart: orchestrator.commands"):
        runtime_of(engine).apply(document)


def test_commands_of_an_orchestrator_started_from_code(start, port):
    address = f"tcp://127.0.0.1:{port}"
    engine = start(enable_command_interface=True, command_zmq_address=address)
    deploy(engine)
    document = document_of(engine)
    commands = {"port": port, "allow": "development"}
    assert document["orchestrator"] == {"maxWorkers": 4, "commands": commands}
    del document["orchestrator"]["commands"]
    assert runtime_of(engine).apply(document).changes == ()
    document["orchestrator"]["commands"] = {**commands, "port": 1}
    with pytest.raises(ManifestConflict, match="restart: orchestrator.commands"):
        runtime_of(engine).apply(document)


def test_inexpressible_commands_are_listed(start, port):
    engine = start(
        enable_command_interface=True,
        command_zmq_address=f"tcp://127.0.0.1:{port}",
        allowed_commands={"ps"},
    )
    assert code_only(engine) == {("orchestrator", "commands"): None}
    assert document_of(engine)["orchestrator"] == {"maxWorkers": 4}


def test_logger_of_an_orchestrator_started_from_code(start):
    engine = start(logger_config=LoggerConfig(level="WARNING"))
    deploy(engine)
    document = document_of(engine)
    assert document["orchestrator"]["logger"] == {"level": "WARNING"}
    del document["orchestrator"]["logger"]
    assert runtime_of(engine).apply(document).changes == ()
    document["orchestrator"]["logger"] = {"level": "INFO"}
    with pytest.raises(ManifestConflict, match="restart: orchestrator.logger"):
        runtime_of(engine).apply(document)


def test_logs_of_an_orchestrator_started_from_code(start):
    engine = start(logs_collect_level="INFO")
    deploy(engine)
    document = document_of(engine)
    assert document["orchestrator"]["logs"] == {"collectLevel": "INFO"}
    assert code_only(engine) == {}
    del document["orchestrator"]["logs"]
    assert runtime_of(engine).apply(document).changes == ()
    document["orchestrator"]["logs"] = {"collectLevel": "ERROR"}
    with pytest.raises(ManifestConflict, match="restart: orchestrator.logs"):
        runtime_of(engine).apply(document)


def test_registered_agents_keep_their_names(start):
    engine = start()
    document = {"version": 1, "deployments": {"app": {"agent": "mine", "replicas": 1}}}
    agents = {"mine": Worker}
    manifest = compile_manifest(document, agents)
    engine.apply(manifest.deployments[0])
    engine.manifest_runtime = ManifestRuntime(engine, manifest, agents)
    described = runtime_of(engine).describe()
    assert described["document"]["deployments"] == document["deployments"]
    assert set(described["agents"]) == {"mine"}


def test_the_runtime_is_created_once(start):
    engine = start()
    assert runtime_of(engine) is runtime_of(engine) is engine.manifest_runtime


class Special(Worker.Config):
    label: str = "own-default"


class Handler:
    def __init__(self):
        self._private = 1


class Random(Worker):
    class Config(Worker.Config):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.id = uuid4().hex


@pytest.mark.parametrize(
    "template",
    [
        AgentTemplate(Worker, Special(ratio=2.0)),
        AgentTemplate(Random),
        AgentTemplate(Worker, Worker.Config(handler=Handler())),
    ],
)
def test_a_replicas_change_keeps_an_unusual_config(start, template):
    engine = start()
    engine.apply(DeploymentSpec("app", template, 1))
    before = engine.resources().deployments["app"]
    document = document_of(engine)
    assert runtime_of(engine).apply(document).changes == ()
    document["deployments"]["app"]["replicas"] = 2
    result = runtime_of(engine).apply(document)
    assert [item.detail for item in result.changes] == ["replicas 1 -> 2"]
    after = engine.resources().deployments["app"]
    assert after.template_key == before.template_key


def test_a_config_kept_whole_takes_no_values(start):
    engine = start()
    engine.apply(DeploymentSpec("app", AgentTemplate(Worker, Special()), 1))
    assert code_only(engine) == {("deployments", "app", "config"): None}
    document = document_of(engine)
    document["deployments"]["app"]["config"] = {"ratio": 2.0}
    with pytest.raises(ManifestError, match="can only be set in code"):
        runtime_of(engine).apply(document)


def test_a_service_that_starts_to_work_is_reported_at_once(start):
    engine = start(PLAIN)
    deploy(engine, "other")
    engine.apply_service(ServiceSpec("app", "missing"))
    document = document_of(engine)
    document["deployments"]["missing"] = {"agent": "Worker", "replicas": 1}
    with pytest.raises(ManifestConflict, match="prune: route /app, service app"):
        runtime_of(engine).apply(document)
    result = runtime_of(engine).apply(document, prune=True)
    assert [(item.kind, item.action) for item in result.changes] == [
        ("deployment", "create"),
        ("route", "delete"),
        ("service", "delete"),
    ]
    assert runtime_of(engine).apply(document, prune=True).changes == ()


def test_a_lost_value_of_any_type_is_described(start):
    class Loose(Worker):
        class Config(Worker.Config):
            target: Any = None

            @check("target", "could not resolve target")
            def resolve_target(self) -> bool:
                self.target = Path(self.target or "/")
                return True

    engine = start()
    engine.apply_config_map(ConfigMapSpec("shared", {"target": "/data"}))
    refs = {"target": ConfigMapRef("shared", "target")}
    engine.apply(DeploymentSpec("app", AgentTemplate(Loose, config_refs=refs), 1))
    engine.remove_config_map("shared")
    assert code_only(engine) == {
        ("deployments", "app", "config", "target"): json.dumps(str(Path("/data")))
    }
    assert runtime_of(engine).apply(document_of(engine)).changes == ()


def test_changing_the_agent_would_lose_a_value_without_its_config_map(start):
    engine = start()
    deploy(engine, "spare", agent=Other)
    config_map_removed(engine)
    document = document_of(engine)
    document["deployments"]["app"]["agent"] = "Other"
    with pytest.raises(ManifestConflict, match="settings made in code"):
        runtime_of(engine).apply(document)


def test_a_described_document_is_a_copy(start):
    engine = start()

    class Tagged(Worker):
        class Config(Worker.Config):
            tags: list[str] = []

    deploy(engine, agent=Tagged, tags=["a"])
    document_of(engine)["deployments"]["app"]["config"]["tags"].append("b")
    assert document_of(engine)["deployments"]["app"]["config"] == {"tags": ["a"]}


def test_a_name_taken_during_the_check_changes_nothing(start, monkeypatch):
    engine = start()
    deploy(engine)
    runtime = runtime_of(engine)
    document = document_of(engine)
    document["configMaps"] = {"new": {"key": 1}}
    document["deployments"]["job"] = {"agent": "Worker", "replicas": 1}
    plan = runtime._plan

    def plan_then_lose_the_name(*args):
        steps = plan(*args)
        only_a_job(engine)  # A Job does not change the generation.
        return steps

    monkeypatch.setattr(runtime, "_plan", plan_then_lose_the_name)
    with pytest.raises(ManifestConflict, match="a Job has this name"):
        runtime.apply(document)
    assert engine.resources().config_maps == {}


def test_an_orchestrator_that_has_not_started_is_refused():
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    try:
        document = document_of(engine)
        document["orchestrator"]["maxWorkers"] = 9
        with pytest.raises(ManifestConflict, match="has not started"):
            runtime_of(engine).apply(document)
        assert engine.config.max_workers == 5
    finally:
        engine.shutdown()


def test_routes_are_removed_although_the_agent_changes(start):
    class Another(BaseThreadAgent):
        def execute(self):
            super().execute()
            self.control_events.stop_event.wait(30)

        @capability(description="Health")
        def health(self) -> str:
            return ""

    engine = start(PLAIN)
    deploy(engine, "spare", agent=Another)
    deploy(engine)
    engine.apply_service(ServiceSpec("app", "app"))
    document = document_of(engine)
    document["deployments"]["app"]["agent"] = "Another"
    document["gateway"]["routes"] = [
        {"path": "/health", "service": "app", "capabilities": ["health"]}
    ]
    result = runtime_of(engine).apply(document, prune=True)
    assert ("route", "/app", "delete") in [
        (item.kind, item.name, item.action) for item in result.changes
    ]
    assert [item.path for item in engine.resources().routes] == ["/health"]


def test_the_description_tells_whether_a_manifest_can_be_applied(start):
    engine = start()
    for preset, expected in (("development", True), ("production", False)):
        answer = CommandHandler(engine, preset).execute_command("get_manifest", [])
        assert answer["writable"] is expected
