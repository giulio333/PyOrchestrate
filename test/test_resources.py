"""What the orchestrator remembers of the resources it was given."""

from dataclasses import replace
from pathlib import Path
from threading import Event, Lock, Thread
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
from PyOrchestrate.core.utilities.validation import check
from PyOrchestrate.core.workloads.spec import (
    config_from_values,
    describe_template,
    prepare_spec,
)
from PyOrchestrate.web_interface.gateway_routes import GatewayConfig, RouteSpec
from test.test_workload_lifecycle import wait_for

validating, release = Event(), Event()


class Waiting(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.control_events.stop_event.wait(30)

    @capability(description="Answer")
    def ping(self) -> str:
        return "pong"


class Sample(Waiting):
    class Config(BaseThreadAgent.Config):
        limit: int = 1
        ratio: float = 1.0
        secret: str = "default-secret"
        path: Path = Path("/x")
        loose = 3

        @check("limit", "could not check limit")
        def check_limit(self) -> bool:
            if self.limit == 99:
                validating.set()
                assert release.wait(10)
            return True

    config: Config


class Derived(Waiting):
    """Its constructor sets more than it is given."""

    class Config(BaseThreadAgent.Config):
        host: str
        url: str

        def __init__(self, host="localhost", **kwargs):
            super().__init__(**kwargs)
            self.host = host
            self.url = f"http://{host}"
            self.id = uuid4().hex
            self._parsed = host.split(".")

    config: Config


class Numbered(Waiting):
    class Config(Sample.Config):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.id = uuid4().hex


class Required(Waiting):
    class Config(BaseThreadAgent.Config):
        host: str
        token: str

        def __init__(self, host, token="default-secret", **kwargs):
            super().__init__(**kwargs)
            self.host = host
            self.token = token

    config: Config


def assigned():
    config = Sample.Config()
    config.limit = 9
    return config


DECLARED = [
    (None, {}, {}),
    (Sample.Config(), {}, {}),
    (Sample.Config(limit=2), {"limit": 2}, {}),
    (Sample.Config(limit=1), {"limit": 1}, {}),
    (assigned(), {"limit": 9}, {}),
    (Sample.Config(path=Path("/y"), loose=4), {}, {"path": '"/y"', "loose": "4"}),
    (Sample.Config(ratio=5), {}, {"ratio": "5"}),
]


@pytest.mark.parametrize("config, values, code_only", DECLARED)
def test_declaration_separates_choices_from_defaults(config, values, code_only):
    declaration = describe_template(AgentTemplate(Sample, config))
    assert (declaration.values, declaration.code_only) == (values, code_only)
    assert (declaration.base is None) == (not code_only)


def test_required_arguments_hide_every_value():
    config = Required.Config("somewhere")
    declaration = describe_template(AgentTemplate(Required, config))
    assert declaration.values == {}
    # The default and the choice cannot be told apart.
    assert declaration.code_only == {"host": None, "token": None}


def test_a_private_attribute_is_kept_but_not_listed():
    config = Sample.Config(limit=2)
    config._note = "private"
    declaration = describe_template(AgentTemplate(Sample, config))
    assert (declaration.values, declaration.code_only) == ({"limit": 2}, {})
    assert declaration.base.config._note == "private"


def test_a_field_computed_from_another_cannot_be_edited_apart():
    declaration = describe_template(AgentTemplate(Derived, Derived.Config("a.b")))
    # Setting host alone would leave the url of the previous one.
    assert declaration.opaque
    assert declaration.code_only == {"host": None, "url": None, "id": None}


def test_a_random_default_does_not_hide_the_choices():
    declaration = describe_template(AgentTemplate(Numbered, Numbered.Config(limit=2)))
    assert not declaration.opaque
    assert declaration.values == {"limit": 2}
    assert set(declaration.code_only) == {"id"}


def test_a_reference_wins_over_the_same_field_in_config():
    refs = {"limit": ConfigMapRef("shared", "limit")}
    template = AgentTemplate(Sample, Sample.Config(limit=2), config_refs=refs)
    declaration = describe_template(template)
    assert (declaration.values, declaration.refs) == ({}, refs)


@pytest.mark.parametrize(
    "template",
    [
        *(AgentTemplate(Sample, config) for config, _, _ in DECLARED),
        AgentTemplate(Sample, Sample.Config(logger_config=LoggerConfig(level="DEBUG"))),
        AgentTemplate(Sample, plugin=Sample.Plugin()),
        AgentTemplate(Derived, Derived.Config("a.b")),
        AgentTemplate(Required, Required.Config("somewhere", limit=2)),
    ],
)
def test_a_config_rebuilt_from_its_declaration_is_the_same(template):
    declaration = describe_template(template)
    base = declaration.base or AgentTemplate(template.agent_class)
    config = base.config
    if declaration.values:
        config = config_from_values(template.agent_class, declaration.values, config)
    spec = DeploymentSpec("sample", template, 1)
    rebuilt = replace(spec, template=replace(base, config=config))
    assert prepare_spec(rebuilt).template_key == prepare_spec(spec).template_key


@pytest.fixture
def engine():
    release.set()
    validating.clear()
    routes = (RouteSpec(service="app", path="/app", capabilities=("ping",)),)
    orchestrator = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            min_ready_time=0,
            gateway=GatewayConfig(port=0, routes=routes),
        )
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        release.set()
        assert orchestrator.shutdown() == []


def sample(replicas=1, refs=None, **config):
    template = AgentTemplate(Sample, Sample.Config(**config), config_refs=refs)
    return DeploymentSpec("app", template, replicas)


def test_resources_are_read_together(engine):
    engine.apply_config_map(ConfigMapSpec("shared", {"limit": 2}))
    engine.apply_service(ServiceSpec("app", "app"))
    engine.apply(sample(2, limit=3))
    engine.apply(JobSpec("job", AgentTemplate(Waiting)))
    resources = engine.resources()
    assert resources.generation == engine.generation == 3
    assert resources.max_workers == 5
    assert set(resources.config_maps) == {"shared"}
    assert resources.services == {"app": ServiceSpec("app", "app")}
    assert resources.routes == engine.config.gateway.routes
    assert set(resources.deployments) == {"app"}
    app = resources.deployments["app"]
    assert (app.agent_class, app.replicas) == (Sample, 2)
    assert app.declaration.values == {"limit": 3}
    assert app.resolved.secret == "default-secret"


def test_equal_settings_from_another_source_update_the_declaration(engine):
    engine.apply_config_map(ConfigMapSpec("shared", {"limit": 2}))
    engine.apply(sample(refs={"limit": ConfigMapRef("shared", "limit")}))
    before = engine.generation
    status = engine.apply(sample(limit=2))
    assert (status.template_revision, status.spec_version) == (1, 1)
    declaration = engine.resources().deployments["app"].declaration
    assert (declaration.values, declaration.refs) == ({"limit": 2}, {})
    assert engine.generation == before + 1


def test_generation_counts_effective_changes(engine):
    assert engine.generation == 0
    routes = (RouteSpec(service="app", path="/new", capabilities=("ping",)),)
    template = AgentTemplate(Waiting)
    changes = [
        lambda: engine.apply_config_map(ConfigMapSpec("shared", {"limit": 2})),
        lambda: engine.apply_service(ServiceSpec("app", "app")),
        lambda: engine.apply(sample(limit=3)),
        lambda: engine.scale("app", 2),
        lambda: engine.resize(6),
        lambda: engine.replace_routes(routes),
    ]
    for number, change in enumerate(changes, 1):
        change()
        assert engine.generation == number
        change()  # The same again changes nothing.
        assert engine.generation == number

    engine.apply(JobSpec("job", template))
    engine.cancel("job")
    for refused in (
        lambda: engine.scale("missing", 1),
        lambda: engine.scale("app", -1),
        lambda: engine.remove("missing"),
        lambda: engine.remove_service("missing"),
        lambda: engine.remove_config_map("missing"),
        lambda: engine.replace_routes((RouteSpec(service="app", capabilities=()),)),
    ):
        with pytest.raises((KeyError, ValueError)):
            refused()
    assert engine.generation == number

    for change in (
        lambda: engine.remove_service("app"),
        lambda: engine.remove_config_map("shared"),
        lambda: engine.remove("app"),
    ):
        change()
        number += 1
        assert engine.generation == number
    assert engine.resources().deployments == {}


def test_a_removed_job_does_not_count(engine):
    engine.apply(JobSpec("job", AgentTemplate(Waiting)))
    engine.remove("job")
    assert engine.generation == 0


def test_outdated_until_rolled_out(engine):
    engine.apply(sample(limit=2))
    wait_for(lambda: engine.workload("app").ready == 1)
    engine.apply(sample(limit=3))
    assert engine.resources().deployments["app"].outdated
    before = engine.generation
    engine.rollout("app")
    assert not engine.resources().deployments["app"].outdated
    assert engine.generation == before + 1
    engine.rollout("app")
    assert engine.generation == before + 1


def test_changes_made_together_count_once(engine):
    with pytest.raises(KeyError):
        with engine._changing():
            engine.apply_config_map(ConfigMapSpec("one", {}))
            engine.apply_config_map(ConfigMapSpec("two", {}))
            assert engine.generation == 0
            engine.remove_config_map("missing")
    assert engine.generation == 1


def test_a_change_waits_for_the_ones_in_progress(engine):
    engine.apply(sample())
    done = Event()

    def scale():
        engine.scale("app", 2)
        done.set()

    thread = Thread(target=scale)
    with engine._changing():
        thread.start()
        assert not done.wait(0.3)
        assert engine.workload("app").desired_replicas == 1
    assert done.wait(5)
    thread.join()


def test_a_slow_validator_does_not_block_other_changes(engine):
    engine.apply(sample())
    release.clear()
    thread = Thread(target=engine.apply, args=(sample(limit=99),))
    thread.start()
    try:
        assert validating.wait(5)
        assert engine.scale("app", 2).desired_replicas == 2
        assert engine.resources().deployments["app"].replicas == 2
    finally:
        release.set()
        thread.join(10)


def test_agent_classes_outlive_their_deployment(engine):
    engine.apply(sample())
    engine.apply(JobSpec("job", AgentTemplate(Waiting)))
    engine.remove("app")
    wait_for(lambda: len(engine.workloads()) == 1)
    assert engine.resources().agent_classes == (Sample,)


def test_each_orchestrator_has_its_own_identity(engine):
    other = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    try:
        assert len({engine.instance_id, other.instance_id}) == 2
        assert other.resources().deployments == {}
    finally:
        other.shutdown()


class Unprintable:
    def __init__(self):
        self.label = "kept"

    def __deepcopy__(self, memo):
        return Unprintable()

    def to_dict(self):
        return {"key": b"\xff", ("a", 1): object}


def test_a_setting_that_cannot_be_shown_does_not_refuse_the_workload(engine):
    engine.apply(sample(handler=Unprintable()))
    assert "handler" in engine.resources().deployments["app"].declaration.code_only


class Special(Sample.Config):
    """Accepted for Sample, with defaults of its own."""

    limit: int = 7
    mode = "fast"


class Conditional(Waiting):
    class Config(BaseThreadAgent.Config):
        mode: str

        def __init__(self, mode="tcp", **kwargs):
            super().__init__(**kwargs)
            self.mode = mode
            if mode == "tcp":
                self.port = 80


class Doubling(Waiting):
    class Config(BaseThreadAgent.Config):
        _level = 1

        @property
        def level(self):
            return self._level

        @level.setter
        def level(self, value):
            self._level = value * 2


class Address(Waiting):
    class Config(BaseThreadAgent.Config):
        host: str = "localhost"

        @property
        def url(self):
            return f"http://{self.host}"


class Frozen(Waiting):
    class Config(BaseThreadAgent.Config):
        host: str

        def __init__(self, host="localhost", tls=None, **kwargs):
            super().__init__(**kwargs)
            self.host = host
            self.tls = tls
            self._frozen = True

        def __setattr__(self, name, value):
            if getattr(self, "_frozen", False):
                raise AttributeError("frozen")
            object.__setattr__(self, name, value)


class Locked(Waiting):
    class Config(BaseThreadAgent.Config):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.lock = Lock()

        def __deepcopy__(self, memo):
            copy = object.__new__(type(self))
            kept = {key: item for key, item in vars(self).items() if key != "lock"}
            vars(copy).update(kept)
            return copy


UNUSUAL = [
    AgentTemplate(Sample, Special(limit=8)),
    AgentTemplate(Conditional, Conditional.Config("unix")),
    AgentTemplate(Doubling, Doubling.Config(level=4)),
    AgentTemplate(Address, Address.Config(url="http://override")),
    AgentTemplate(Frozen, Frozen.Config("somewhere", tls="on")),
    AgentTemplate(Frozen, Frozen.Config("somewhere")),
]


@pytest.mark.parametrize("template", UNUSUAL)
def test_a_config_that_cannot_be_rebuilt_is_kept_whole(engine, template):
    engine.apply(DeploymentSpec("app", template, 1))
    declaration = engine.resources().deployments["app"].declaration
    assert declaration.opaque
    assert declaration.values == {}
    assert set(declaration.code_only.values()) <= {None}
    before = engine.resources()
    again = replace(declaration.base, config_refs=None)
    engine.apply(DeploymentSpec("app", again, 1))
    assert engine.workload("app").template_revision == 1
    assert engine.resources() == before


def test_a_config_that_changes_when_copied_is_accepted(engine):
    template = AgentTemplate(Locked, Locked.Config())
    engine.apply(DeploymentSpec("app", template, 1))
    engine.apply(DeploymentSpec("app", template, 1))
    assert engine.generation == 1


def test_a_random_default_is_drawn_once(engine):
    engine.apply(DeploymentSpec("app", AgentTemplate(Derived), 1))
    item = engine.resources().deployments["app"]
    assert item.declaration.base.config.id == item.resolved.id


class Handler:
    def __init__(self):
        self._private = 1


def test_applying_the_same_template_again_does_not_count(engine):
    # Its text holds a memory address, which differs in every copy.
    spec = sample(handler=Handler())
    engine.apply(spec)
    engine.apply(spec)
    assert engine.generation == 1


def test_a_plugin_changed_by_the_caller_does_not_change_the_declaration():
    plugin = Sample.Plugin()
    declaration = describe_template(AgentTemplate(Sample, None, plugin))
    plugin.added = 1
    assert not hasattr(declaration.base.plugin, "added")


def test_a_setting_that_holds_a_config_is_not_shown():
    child = AgentTemplate(Sample, Sample.Config())
    config = Sample.Config(workloads=[DeploymentSpec("child", child, 1)])
    declaration = describe_template(AgentTemplate(Sample, config))
    # Its defaults may hold a secret, and cannot be told from the choices.
    assert declaration.code_only == {"workloads": None}


def test_a_rollout_without_replicas_does_not_count(engine):
    engine.apply(sample(0, limit=2))
    engine.apply(sample(0, limit=3))
    before = engine.generation
    engine.rollout("app")
    assert engine.generation == before
