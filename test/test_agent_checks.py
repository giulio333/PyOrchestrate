"""What `check_agent_class` finds in the way a class uses its template."""

from collections.abc import Iterator
import functools
import importlib.util
import inspect
from multiprocessing.process import BaseProcess
import os
from pathlib import Path
import sys
from threading import Thread
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import (
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
)
from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.agent.checks import (
    NEEDS_SUPER,
    Check,
    check_agent_class,
    names_in,
)
from PyOrchestrate.core.agent.description import describe_agent_class
from PyOrchestrate.core.agent.periodic_agent import PeriodicAgent
from PyOrchestrate.core.agent.template_info import framework_method, template_of
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.base.base import BaseClass
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator import RunMode
from test.test_workload_lifecycle import wait_for

EXAMPLES = Path(__file__).parent.parent / "examples"
FINAL = "final-overridden"
SUPER = "super-not-called"
TEMPLATES = [
    BaseProcessAgent,
    BaseThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
]


def bare(function):
    def wrapper(*args):
        return function(*args)

    return wrapper


def wrapped(function):
    @functools.wraps(function)
    def wrapper(*args):
        return function(*args)

    return wrapper


def silent(self) -> None:
    """Does not call the template."""


def works(self) -> None:
    """Calls the template, which only `execute` of a base agent needs."""
    BaseAgent.execute(self)


def agent(template: type, **members: object) -> type:
    """An agent of a template with these members, and the work it has to have."""
    work = {hook.name: works for hook in template_of(template).hooks if hook.required}
    return type("Made", (template,), {**work, **members})


def found(cls: type) -> list[tuple[str, str]]:
    return [(c.level, c.code) for c in check_agent_class(cls) if c.level != "tip"]


def only(cls: type) -> Check:
    (check,) = [c for c in check_agent_class(cls) if c.level != "tip"]
    return check


@pytest.mark.parametrize(
    ("template", "method", "level"),
    [
        (PeriodicThreadAgent, "setup", "mistake"),
        (PoolThreadAgent, "setup", "mistake"),
        (LoopingThreadAgent, "setup", "warning"),
        (BaseThreadAgent, "setup", "warning"),
        (BaseThreadAgent, "execute", "warning"),
        (PoolThreadAgent, "on_close", "warning"),
        (PeriodicThreadAgent, "on_close", None),
        (PeriodicThreadAgent, "on_stop", None),
        (PeriodicThreadAgent, "runner", None),
        (LoopingThreadAgent, "cycle", None),
        (PoolThreadAgent, "pre_runner", None),
    ],
)
def test_super_is_asked_only_where_the_template_does_something(template, method, level):
    cls = agent(template, **{method: silent})
    assert found(cls) == ([(level, SUPER)] if level else [])


def test_the_text_says_what_is_lost():
    check = only(agent(PeriodicThreadAgent, setup=silent))
    assert check.title == "setup() does not call super().setup()"
    assert check.text == (
        "The template creates its timer there, and the agent fails without it. "
        "Call it first."
    )
    assert (check.file, check.line) == (
        "test_agent_checks.py",
        silent.__code__.co_firstlineno,
    )


class CallsSuper(PeriodicThreadAgent):
    def setup(self) -> None:
        super().setup()

    def runner(self) -> None:
        super().runner()


class CallsByName(PeriodicThreadAgent):
    def setup(self) -> None:
        PeriodicAgent.setup(self)

    def runner(self) -> None:
        super().runner()


class CallsWithGetattr(PeriodicThreadAgent):
    def setup(self) -> None:
        getattr(super(), "setup")()

    def runner(self) -> None:
        super().runner()


class CallsInside(PeriodicThreadAgent):
    def setup(self) -> None:
        def later() -> None:
            super(CallsInside, self).setup()

        later()

    def runner(self) -> None:
        super().runner()


class CallsUnderDecorators(PeriodicThreadAgent):
    @bare
    @wrapped
    def setup(self) -> None:
        super().setup()

    def runner(self) -> None:
        super().runner()


@pytest.mark.parametrize(
    "cls",
    [CallsSuper, CallsByName, CallsWithGetattr, CallsInside, CallsUnderDecorators],
)
def test_a_call_is_found_however_it_is_written(cls):
    assert found(cls) == []


@pytest.mark.parametrize("decorator", [bare, wrapped])
def test_a_missing_call_is_seen_under_a_decorator(decorator):
    cls = agent(PeriodicThreadAgent, setup=decorator(silent))
    assert found(cls) == [("mistake", SUPER)]


def test_a_docstring_that_names_the_method_is_not_a_call():
    class Says(CallsSuper):
        def setup(self) -> None:
            "Call setup of the template, later."

    assert found(Says) == [("mistake", SUPER)]


def test_what_is_not_a_plain_function_is_not_judged():
    cls = agent(PeriodicThreadAgent, setup=functools.partialmethod(silent))
    assert found(cls) == []


def test_the_chain_is_followed_to_where_it_breaks():
    broken = agent(PeriodicThreadAgent, setup=silent)

    class Leaf(broken):  # type: ignore[misc, valid-type]
        def setup(self) -> None:
            super().setup()

    assert only(Leaf).line == silent.__code__.co_firstlineno

    class Covers(CallsSuper):
        def setup(self) -> None:
            self.ready = True

    assert only(Covers).line == Covers.setup.__code__.co_firstlineno


def test_a_final_method_overridden():
    mistake = only(agent(PeriodicThreadAgent, cycle=silent))
    assert (mistake.level, mistake.code) == ("mistake", FINAL)
    assert mistake.title == "cycle() must not be overridden"
    assert mistake.text == (
        "It belongs to the Periodic template, and this version never calls "
        "super().cycle(). Move this code to runner()."
    )

    class Logs(CallsSuper):
        def cycle(self) -> None:  # type: ignore[misc]
            super().cycle()

    warning = only(Logs)
    assert (warning.level, warning.code) == ("warning", FINAL)
    assert warning.text == (
        "It works because it calls super().cycle(), but the template may change it. "
        "Move this code to runner()."
    )


@pytest.mark.parametrize(
    ("template", "method", "hint"),
    [
        (PeriodicThreadAgent, "validate_config", "Config.validate()"),
        (PeriodicThreadAgent, "stop", "on_stop()"),
        (LoopingThreadAgent, "execute", "cycle()"),
        (PoolThreadAgent, "runner", "pre_runner()"),
    ],
)
def test_a_final_method_says_where_the_code_goes(template, method, hint):
    check = only(agent(template, **{method: silent}))
    assert check.level == "mistake" and check.text.endswith(
        f"Move this code to {hint}."
    )


class Extends(PeriodicThreadAgent.Config):
    zone: str = "a"


class Incomplete(BaseAgent.Config):
    zone: str = "a"


class Complete(BaseAgent.Config):
    execution_interval: float = 1
    delay_compensation: bool = False
    limit: int = -1


class CompleteWhenBuilt(BaseAgent.Config):
    def __init__(self, **options: object) -> None:
        super().__init__(execution_interval=1, **options)
        self.delay_compensation = False
        self.limit = -1


class Undefined(BaseAgent.Config):
    execution_interval: float
    delay_compensation: bool = False
    limit: int = -1


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (Extends, []),
        (PeriodicThreadAgent.Config, []),
        (Incomplete, [("mistake", "config-settings-missing")]),
        (Undefined, [("mistake", "config-settings-missing")]),
        (Complete, [("warning", "config-not-extended")]),
        (CompleteWhenBuilt, [("warning", "config-not-extended")]),
    ],
)
def test_config_of_a_periodic_agent(config, expected):
    assert found(agent(PeriodicThreadAgent, Config=config)) == expected


def test_config_texts():
    missing = only(agent(PeriodicThreadAgent, Config=Incomplete))
    assert missing.title == "Config lacks settings of the Periodic template"
    assert missing.text == (
        "Missing: execution_interval, delay_compensation, limit. "
        "Make it extend PeriodicThreadAgent.Config."
    )
    assert only(agent(PeriodicThreadAgent, Config=Complete)).text == (
        "It has every setting, but not their validation. "
        "Make it extend PeriodicThreadAgent.Config."
    )


def test_config_of_a_base_agent_loses_nothing():
    class Plain(BaseClass.Config):
        zone: str = "a"

    class Works(BaseThreadAgent):
        Config = Plain

        def execute(self) -> None:
            super().execute()

    assert found(Works) == []


class Bare(PeriodicThreadAgent):
    def setup(self) -> None:
        super().setup()

    def runner(self) -> None:
        super().runner()

    def read(self) -> None:
        return None

    def told(self) -> None:
        """Tells."""

    def _private(self) -> None:
        return None

    @capability(description="Latest reading")
    def latest(self) -> float:
        return 0.0


def test_one_tip_for_all_docstrings():
    (tip,) = check_agent_class(Bare)
    assert (tip.level, tip.code) == ("tip", "docstrings-missing")
    assert tip.title == "Say what it does"
    assert tip.text == "Add a docstring to: Bare, runner(), read()."
    assert tip.line == Bare.runner.__code__.co_firstlineno


def test_no_tip_when_everything_is_told():
    class Told(PeriodicThreadAgent):
        """Works."""

        class Config(PeriodicThreadAgent.Config):
            pass

        config: Config

        def runner(self) -> None:
            """Work."""
            super().runner()

    assert check_agent_class(Told) == ()


def test_config_and_plugin_are_to_be_annotated():
    class Untyped(PeriodicThreadAgent):
        """Works."""

        class Config(PeriodicThreadAgent.Config):
            pass

        class Plugin(PeriodicThreadAgent.Plugin):
            pass

        def runner(self) -> None:
            """Work."""
            super().runner()

    config, plugin = check_agent_class(Untyped)
    assert (config.level, config.code) == ("tip", "annotation-missing")
    assert config.title == "Config is not declared"
    assert config.text == (
        "Add config: Config to the class, so that a type checker knows it."
    )
    assert plugin.text.startswith("Add plugin: Plugin to the class")


def test_worst_first_and_part_of_the_description():
    cls = agent(PeriodicThreadAgent, setup=silent, Config=Complete)
    levels = [check.level for check in check_agent_class(cls)]
    assert levels == ["mistake", "warning", "tip", "tip"]
    assert describe_agent_class(cls).checks == check_agent_class(cls)


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda cls: cls.__name__)
def test_what_needs_super_is_what_does_something(template):
    info = template_of(template)
    does_something = {
        hook.name
        for hook in info.hooks
        if framework_method(template, hook.name)[1].__code__.co_names
    }
    assert {name for key, name in NEEDS_SUPER if key == info.key} == does_something


def agents_in_examples() -> Iterator[type]:
    for path in sorted(EXAMPLES.rglob("*.py")):
        name = f"_example_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except ModuleNotFoundError:
            continue  # An example with a dependency of its own.
        finally:
            del sys.modules[name]
        for value in vars(module).values():
            if (
                isinstance(value, type)
                and issubclass(value, BaseAgent)
                and issubclass(value, (Thread, BaseProcess))
                and value.__module__ == name
                and not inspect.isabstract(value)
            ):
                yield value


def test_examples_have_no_mistake_nor_warning():
    classes = list(agents_in_examples())
    assert len(classes) >= 20
    assert {cls.__qualname__: found(cls) for cls in classes if found(cls)} == {}


def test_names_under_decorators_and_in_calls():
    def call(self) -> None:
        self.start(timeout=1)

    assert {"start", "timeout"} <= names_in(bare(call))
    assert names_in(None) == set()


class NeverWorks(PeriodicThreadAgent):
    worked = False

    def cycle(self) -> None:  # type: ignore[misc]
        time.sleep(0.01)

    def runner(self) -> None:
        NeverWorks.worked = True


class NoTimer(PeriodicThreadAgent):
    def setup(self) -> None:
        return None

    def runner(self) -> None:
        super().runner()


class CycleWithSuper(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        execution_interval: float = 0.01
        limit: int = 2

    config: Config

    def cycle(self) -> None:  # type: ignore[misc]
        super().cycle()

    def runner(self) -> None:
        super().runner()


class NoSettings(PeriodicThreadAgent):
    Config = Incomplete  # type: ignore[assignment]

    def runner(self) -> None:
        super().runner()


class Quick(PeriodicThreadAgent.Config):
    execution_interval: float = 0.01
    limit: int = 1


class NetMixin:
    def setup(self) -> None:
        self.net = "open"


class CallsBothParents(NetMixin, PeriodicThreadAgent):
    Config = Quick

    def setup(self) -> None:
        PeriodicThreadAgent.setup(self)
        NetMixin.setup(self)

    def runner(self) -> None:
        super().runner()


class Refuses(PeriodicThreadAgent):
    Config = Quick

    def setup(self) -> None:
        raise NotImplementedError

    def runner(self) -> None:
        super().runner()


class SkipsABase(Refuses):
    def setup(self) -> None:
        Template.setup(self)


Template = PeriodicThreadAgent


class CallsFromItsOwnMethod(PeriodicThreadAgent):
    Config = Quick

    def setup(self) -> None:
        self._prepare()

    def _prepare(self) -> None:
        super().setup()

    def runner(self) -> None:
        super().runner()


def prepare(agent: PeriodicThreadAgent) -> None:
    PeriodicThreadAgent.setup(agent)


class CallsFromAFunction(PeriodicThreadAgent):
    Config = Quick

    def setup(self) -> None:
        prepare(self)

    def runner(self) -> None:
        super().runner()


def template_first(function):
    def wrapper(self):
        getattr(super(type(self), self), function.__name__)()
        return function(self)

    return wrapper


class CallsFromItsDecorator(PeriodicThreadAgent):
    Config = Quick

    @template_first
    def setup(self) -> None:
        self.net = "open"

    def runner(self) -> None:
        super().runner()


class ComputedSettings(PeriodicThreadAgent):
    class Config(BaseAgent.Config):
        delay_compensation: bool = False
        limit: int = 1

        @property
        def execution_interval(self) -> float:
            return 0.01

        def validate(self) -> list:
            return super().validate()

    config: Config  # type: ignore[assignment]

    def runner(self) -> None:
        super().runner()


class NeverUsed:
    """After the template: Python takes the methods of the template."""

    def setup(self) -> None:
        raise AssertionError("not called")

    def stop(self) -> None:
        raise AssertionError("not called")


class MixinAfter(PeriodicThreadAgent, NeverUsed):
    Config = Quick

    def runner(self) -> None:
        super().runner()


CORRECT = [
    CallsBothParents,
    SkipsABase,
    CallsFromItsOwnMethod,
    CallsFromAFunction,
    CallsFromItsDecorator,
    ComputedSettings,
    MixinAfter,
]


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    orchestrator = Orchestrator(
        Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            max_workers=8,
            check_interval=0.1,
            enable_command_interface=False,
        )
    )
    orchestrator.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()


@pytest.mark.parametrize("cls", CORRECT, ids=lambda cls: cls.__name__)
def test_a_correct_agent_has_no_mistake(cls):
    assert [item for item in found(cls) if item[0] == "mistake"] == []
    # Its own Config loses the validation of the template's, and works.
    expected = [("warning", "config-not-extended")] if cls is ComputedSettings else []
    assert found(cls) == expected


def test_the_correct_agents_work(engine):
    for cls in CORRECT:
        engine.apply(JobSpec(cls.__name__, cls))
    wait_for(lambda: all(item.result is not None for item in engine.workloads()))
    results = {item.name: item.result for item in engine.workloads()}
    assert results == {cls.__name__: OutcomeKind.SUCCEEDED for cls in CORRECT}


class NoSuperExecute(BaseThreadAgent):
    def execute(self) -> None:
        return None


class OwnSettings(PeriodicThreadAgent):
    class Config(BaseAgent.Config):
        execution_interval: float = 0.01
        delay_compensation: bool = False
        limit: int = 1

    config: Config  # type: ignore[assignment]

    def runner(self) -> None:
        super().runner()


def test_agents_with_a_warning_work(engine):
    for cls in (NoSuperExecute, OwnSettings):
        assert [level for level, _ in found(cls)] == ["warning"]
        engine.apply(JobSpec(cls.__name__, cls))
    wait_for(lambda: all(item.result is not None for item in engine.workloads()))
    assert {item.result for item in engine.workloads()} == {OutcomeKind.SUCCEEDED}


class SaysWhereItStops(PeriodicProcessAgent):
    class Config(PeriodicProcessAgent.Config):
        folder: str = ""
        execution_interval: float = 0.05
        by_itself: bool = False

    config: Config

    def _say(self, name: str) -> None:
        Path(self.config.folder, name).write_text(str(os.getpid()))

    def runner(self) -> None:
        super().runner()
        if self.config.by_itself:
            self.stop()

    def on_stop(self) -> None:
        self._say("on_stop")

    def on_close(self) -> None:
        self._say("on_close")


@pytest.mark.parametrize("by_itself", [False, True])
def test_where_on_stop_of_a_process_agent_runs(engine, tmp_path, by_itself):
    """What the life cycle says of `on_stop` and `on_close`."""
    config = SaysWhereItStops.Config(folder=str(tmp_path), by_itself=by_itself)
    spec = AgentTemplate(SaysWhereItStops, config)
    engine.apply(JobSpec("stops", spec))
    if not by_itself:
        wait_for(lambda: engine.workload("stops").ready == 1)
        engine.cancel("stops")
    wait_for(lambda: (tmp_path / "on_close").exists())
    wait_for(lambda: engine.workload("stops").result is not None)
    stopped, closed = (
        int((tmp_path / name).read_text()) for name in ("on_stop", "on_close")
    )
    assert closed != os.getpid()
    assert stopped == (closed if by_itself else os.getpid())


def test_engine_agrees(engine):
    """The levels say what an orchestrator does with such classes."""
    assert [c.level for c in check_agent_class(NeverWorks)][0] == "mistake"
    engine.apply(DeploymentSpec("never-works", NeverWorks, 1))
    engine.apply(DeploymentSpec("no-settings", NoSettings, 1))
    engine.apply(JobSpec("no-timer", NoTimer))
    engine.apply(JobSpec("with-super", CycleWithSuper))
    wait_for(lambda: engine.workload("never-works").ready == 1)
    wait_for(lambda: engine.workload("no-timer").result is not None)
    wait_for(lambda: engine.workload("with-super").result is not None)
    wait_for(lambda: engine.workload("no-settings").attempts_started >= 2)
    assert engine.workload("no-timer").result is OutcomeKind.FAILED
    assert engine.workload("with-super").result is OutcomeKind.SUCCEEDED
    assert "execution_interval" in (engine.workload("no-settings").reason or "")
    assert not NeverWorks.worked
