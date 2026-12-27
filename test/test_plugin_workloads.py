"""Plugins of the smallest shapes in agents started by apply()."""

import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.plugins import PluginProtocol
from PyOrchestrate.core.workloads.spec import prepare_spec

# What the plugins of the agents that run in this process were asked to do.
_CALLS: list[str] = []


class Bare(PluginProtocol):
    def initialize(self):
        _CALLS.append("initialize")

    def finalize(self):
        _CALLS.append("finalize")


class RequiredBare(Bare):
    # On the class: an instance attribute would give the plugin something to hold.
    required = True


class OtherBare(Bare):
    pass


class Slotted(Bare):
    __slots__ = ("address",)


# Each of these holds its content where vars() does not look.
class Listed(Bare, list):
    pass


class Mapped(Bare, dict):
    pass


class Named(Bare, str):
    pass


class Numbered(Bare, int):
    pass


class Calling(Bare):
    def __call__(self):
        pass


class Nothing:
    pass


class Holder(Bare):
    def __init__(self):
        self.value = Nothing()


class ThreadUser(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        p: PluginProtocol

    plugin: Plugin

    def execute(self):
        super().execute()


class ProcessUser(BaseProcessAgent):
    class Plugin(BaseProcessAgent.Plugin):
        p: PluginProtocol

    plugin: Plugin

    def execute(self):
        super().execute()


class Declared(BaseThreadAgent):
    class Plugin(BaseThreadAgent.Plugin):
        p = RequiredBare()

    plugin: Plugin

    def execute(self):
        super().execute()


def run_job(agent_class, plugin=None) -> OutcomeKind:
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        engine.apply(JobSpec("j", AgentTemplate(agent_class, plugin=plugin)))
        engine.join()
    finally:
        engine.shutdown()
    return engine.workload("j").result


def key_of(plugin):
    template = AgentTemplate(ThreadUser, plugin=ThreadUser.Plugin(p=plugin))
    return prepare_spec(JobSpec("j", template)).template_key


@pytest.mark.parametrize(
    "agent_class, plugin",
    [
        (ThreadUser, ThreadUser.Plugin(p=RequiredBare())),
        (Declared, None),
    ],
)
def test_a_bare_plugin_runs_in_a_thread_agent(agent_class, plugin):
    _CALLS.clear()

    assert run_job(agent_class, plugin) is OutcomeKind.SUCCEEDED
    assert _CALLS == ["initialize", "finalize"]


def test_a_bare_plugin_runs_in_a_process_agent():
    plugin = ProcessUser.Plugin(p=RequiredBare())

    assert run_job(ProcessUser, plugin) is OutcomeKind.SUCCEEDED


def test_the_same_bare_plugin_keeps_the_key():
    assert key_of(Bare()) == key_of(Bare())


def test_another_bare_plugin_class_changes_the_key():
    assert key_of(Bare()) != key_of(OtherBare())


@pytest.mark.parametrize(
    "plugin_class", [Slotted, Listed, Mapped, Named, Numbered, Calling, Holder]
)
def test_a_plugin_apply_cannot_compare_is_refused(plugin_class):
    with pytest.raises(ValueError, match="unsupported value"):
        key_of(plugin_class())
