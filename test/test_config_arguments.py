"""What the arguments of a `Config` and of a `Plugin` container become."""

from pathlib import Path

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    PeriodicThreadAgent,
    PoolThreadAgent,
)
from PyOrchestrate.core.plugins.plugin_manager import PluginManager
from PyOrchestrate.core.workloads.spec import prepare_spec
from test.submitting import free_address
from test.test_internal_service import running_engine
from test.test_plugin_instantiation import MockPlugin


class ThreadWriter(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        path: str
        url: str = "default"

    config: Config

    def execute(self):
        super().execute()
        Path(self.config.path).write_text(self.config.url)


class ProcessWriter(BaseProcessAgent):
    class Config(BaseProcessAgent.Config):
        path: str
        url: str = "default"

    config: Config

    def execute(self):
        super().execute()
        Path(self.config.path).write_text(self.config.url)


def test_the_last_assignment_to_a_field_wins():
    config = ThreadWriter.Config(url="a")
    assert config.url == "a"

    config.url = "b"

    assert config.url == "b"
    assert config.to_dict()["url"] == "b"


@pytest.mark.parametrize("agent", [ThreadWriter, ProcessWriter])
def test_the_agent_runs_with_the_assigned_value(agent, tmp_path):
    written = tmp_path / "url"
    config = agent.Config(url="a", path=str(written))
    config.url = "b"

    with running_engine() as engine:
        engine.apply(JobSpec("writer", AgentTemplate(agent, config)))
        engine.join()

    assert written.read_text() == "b"


def _keys(config):
    prepared = prepare_spec(JobSpec("writer", AgentTemplate(ThreadWriter, config)))
    return prepared.template_key, prepared.definition_key


def test_a_field_counts_the_same_whether_passed_or_assigned():
    """The keys decide whether a new template starts a rollout."""
    passed = ThreadWriter.Config(url="b")
    assigned = ThreadWriter.Config(url="a")
    before = _keys(assigned)
    assigned.url = "b"

    assert _keys(assigned) == _keys(passed)
    assert _keys(assigned) != before


def test_a_plugin_assigned_after_the_constructor_is_the_one_that_runs():
    class Plugin(Orchestrator.Plugin):
        store = MockPlugin("default")

    plugins = Plugin(late=MockPlugin("late"), store=MockPlugin("passed"))
    plugins.store = MockPlugin("assigned")
    manager = PluginManager(plugins)
    manager.initialize_plugins()

    found = manager._plugin_instances or []
    assert [(name, plugin.value) for name, plugin in found] == [
        ("store", "assigned"),
        ("late", "late"),
    ]


def test_an_assignment_in_the_constructor_wins_over_the_argument():
    class Config(BaseThreadAgent.Config):
        url: str = "default"

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.url = "fixed"

    assert Config(url="a").url == "fixed"


def test_an_argument_goes_to_the_property_of_its_name():
    class Config(BaseThreadAgent.Config):
        _url = "default"

        @property
        def url(self):
            return self._url

        @url.setter
        def url(self, value):
            self._url = value.lower()

        @property
        def host(self):
            return "localhost"

    assert Config(url="A").url == "a"
    with pytest.raises(AttributeError):
        Config(host="a")


class Reader(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        url: str = "default"
        folder: str
        parse = len
        kind = dict


class DeepReader(Reader):
    class Config(Reader.Config):
        pass


@pytest.mark.parametrize("config", [Reader.Config, DeepReader.Config])
@pytest.mark.parametrize(
    "field, value",
    [("url", "a"), ("folder", "/x"), ("parse", str), ("kind", list), ("limit", 3)],
)
def test_a_declared_field_is_an_argument(config, field, value):
    assert getattr(config(**{field: value}), field) == value


@pytest.mark.parametrize(
    "config, field, closest",
    [
        (Orchestrator.Config, "max_worker", "max_workers"),
        (Orchestrator.Config, "logger_confg", "logger_config"),
        (PoolThreadAgent.Config, "workload", "workloads"),
        (Reader.Config, "ulr", "url"),
        (Reader.Config, "foldr", "folder"),
        (Reader.Config, "limits", "limit"),
        (DeepReader.Config, "ulr", "url"),
    ],
)
def test_a_misspelled_setting_is_refused_with_the_closest_name(config, field, closest):
    with pytest.raises(TypeError) as refused:
        config(**{field: "a"})

    assert str(refused.value) == f"unknown setting '{field}', did you mean '{closest}'?"


@pytest.mark.parametrize("field", ["token", "to_dct", "validate", "mro"])
def test_an_unknown_setting_like_no_other_names_the_class(field):
    with pytest.raises(TypeError) as refused:
        Reader.Config(**{field: "a"})

    expected = f"unknown setting '{field}': Reader.Config does not declare it"
    assert str(refused.value) == expected


def test_unknown_commands_are_refused_before_anything_is_open():
    address = free_address()
    plugins = Orchestrator.Plugin(store=MockPlugin())

    def create(*commands: str) -> Orchestrator:
        return Orchestrator(
            Orchestrator.Config(
                command_zmq_address=address, allowed_commands=set(commands)
            ),
            plugins,
        )

    with pytest.raises(ValueError) as refused:
        create("ps", "shutdwon", "histroy")

    assert str(refused.value) == (
        "unknown commands in allowed_commands: 'histroy', 'shutdwon'"
    )
    assert not getattr(plugins, "store")._initialized
    orchestrator = create("ps", "shutdown")
    try:
        assert orchestrator.command_interface is not None
        handler = orchestrator.command_interface.command_handler
        assert handler.permissions.of("cli") == {"ps", "shutdown", "commands"}
    finally:
        orchestrator.shutdown()
