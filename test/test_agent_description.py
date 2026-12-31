"""What `describe_agent_class` tells of an agent class, without running it."""

from collections import UserDict
from dataclasses import asdict
import functools
from importlib import import_module
import json
from pathlib import Path
import runpy
import sys
from typing import (
    Annotated,
    Any,
    Callable,
    ForwardRef,
    Generic,
    List,
    Literal,
    Optional,
    TypeVar,
)

import pytest
from zmq import PUSH

from PyOrchestrate.core.agent import (
    AsyncProcessAgent,
    AsyncThreadAgent,
    BaseProcessAgent,
    BaseThreadAgent,
    ConsumerProcessAgent,
    ConsumerThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
    ProgramProcessAgent,
    ProgramThreadAgent,
)
from PyOrchestrate.core.agent.description import (
    NamedType,
    Setting,
    annotation_text,
    describe_agent_class,
)
from PyOrchestrate.core.agent.template_info import template_of, user_classes
from PyOrchestrate.core.capabilities import ErrorSpec, ServiceError, capability
from PyOrchestrate.core.plugins import ZeroMQPushPull

TEMPLATES = [
    AsyncProcessAgent,
    AsyncThreadAgent,
    BaseProcessAgent,
    BaseThreadAgent,
    ConsumerProcessAgent,
    ConsumerThreadAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    PoolProcessAgent,
    PoolThreadAgent,
    ProgramProcessAgent,
    ProgramThreadAgent,
]


class NotRead(ServiceError):
    """No reading yet."""

    reason = "not_read"


class Probe(PeriodicThreadAgent):
    """Reads a probe.

    Twice a second.
    """

    def setup(self) -> None:
        super().setup()

    def runner(self) -> None:
        super().runner()

    def read(self, channel: int, retries: int = 3) -> float:
        """Read a channel."""
        return 0.0

    def _retry(self):
        return None

    @staticmethod
    def scale(value: float) -> float:
        return value

    @property
    def broken(self) -> int:
        raise AssertionError("evaluated")

    @capability(description="Latest reading", errors=[NotRead])
    def latest(self) -> float:
        return 0.0


class Overrides(PeriodicThreadAgent):
    def cycle(self) -> None:  # type: ignore[misc]
        return None

    def runner(self) -> None:
        super().runner()


class Shared(PeriodicThreadAgent):
    def runner(self) -> None:
        super().runner()


class Leaf(Shared):
    pass


def steps_of(cls: type) -> dict[str, Any]:
    return {step.name: step for step in describe_agent_class(cls).life_cycle}


def methods_of(cls: type) -> dict[str, Any]:
    return {method.name: method for method in describe_agent_class(cls).methods}


def test_identity():
    probe = describe_agent_class(Probe)
    assert (probe.name, probe.module) == ("Probe", __name__)
    assert probe.file == "test_agent_description.py"
    assert probe.doc == "Reads a probe.\n\nTwice a second."
    assert (probe.template, probe.runs_in, probe.bases) == ("Periodic", "thread", ())
    assert probe.line == vars(Probe).get("__firstlineno__")


def test_life_cycle_is_told_in_order():
    steps = describe_agent_class(Probe).life_cycle
    assert [(s.name, s.status, s.required) for s in steps] == [
        ("setup", "written", False),
        ("runner", "written", True),
        ("on_stop", "template", False),
        ("on_close", "template", False),
    ]
    assert [s.name for s in steps if s.repeats] == ["runner"]
    assert steps[2].method is None
    assert describe_agent_class(Probe).managed == (
        "run",
        "stop",
        "execute",
        "cycle",
    )


def test_methods_leave_out_life_cycle_and_capabilities():
    methods = methods_of(Probe)
    assert set(methods) == {"read", "_retry", "scale", "broken"}
    read = methods["read"]
    assert read.signature == "(channel: int, retries: int = ...)"
    assert (read.returns, read.doc, read.kind) == ("float", "Read a channel.", "method")
    assert (read.file, read.line) == (
        "test_agent_description.py",
        Probe.read.__code__.co_firstlineno,
    )
    assert not read.internal and read.defined_in is None
    assert methods["_retry"].internal and methods["_retry"].doc is None
    assert methods["_retry"].returns is None
    assert (methods["scale"].kind, methods["scale"].signature) == (
        "static",
        "(value: float)",
    )
    assert (methods["broken"].kind, methods["broken"].signature) == ("property", None)
    assert methods["broken"].returns == "int"


def test_capabilities_are_told_apart():
    (latest,) = describe_agent_class(Probe).capabilities
    assert (latest.method.name, latest.method.returns) == ("latest", "float")
    assert (latest.description, latest.side_effects, latest.timeout) == (
        "Latest reading",
        False,
        30.0,
    )
    assert latest.input_schema["properties"] == {}
    assert latest.output_schema == {"type": "number"}
    assert latest.errors == (ErrorSpec("not_read", "No reading yet."),)


def test_final_override_is_forbidden():
    steps = describe_agent_class(Overrides).life_cycle
    assert [(s.name, s.status) for s in steps][:3] == [
        ("setup", "template"),
        ("cycle", "forbidden"),
        ("runner", "written"),
    ]
    assert steps[1].method.line == Overrides.cycle.__code__.co_firstlineno
    assert methods_of(Overrides) == {}


def test_a_final_method_outside_the_life_cycle_stays_among_the_methods():
    class Validates(Shared):
        def validate_config(self) -> None:  # type: ignore[misc]
            return None

    assert set(methods_of(Validates)) == {"validate_config"}
    assert "validate_config" not in steps_of(Validates)


def test_a_base_of_the_user_counts_as_written():
    runner = steps_of(Leaf)["runner"]
    assert runner.status == "written" and runner.method.defined_in == "Shared"
    assert describe_agent_class(Leaf).bases == ("Shared",)
    assert describe_agent_class(Leaf).file == "test_agent_description.py"


def test_a_mixin_of_the_user_counts_as_written():
    class Closes:
        def on_close(self) -> None:
            return None

        def helper(self) -> None:
            return None

    class Mixed(Closes, Shared):
        pass

    on_close = steps_of(Mixed)["on_close"]
    assert on_close.status == "written" and on_close.method.defined_in == "Closes"
    assert methods_of(Mixed)["helper"].defined_in == "Closes"


def test_on_stop_tells_where_it_runs():
    class InProcess(PeriodicProcessAgent):
        def runner(self) -> None:
            super().runner()

    assert "on a copy of the agent" in steps_of(InProcess)["on_stop"].summary
    assert "on a copy of the agent" not in steps_of(Probe)["on_stop"].summary


def test_class_of_a_script(tmp_path):
    script = tmp_path / "script.py"
    script.write_text(
        "from PyOrchestrate.core.agent import BaseThreadAgent\n"
        "class Worker(BaseThreadAgent):\n"
        "    def execute(self):\n"
        "        super().execute()\n"
    )
    worker = runpy.run_path(str(script), run_name="__main__")["Worker"]
    described = describe_agent_class(worker)
    assert (described.module, described.file) == ("__main__", "script.py")
    assert str(tmp_path) not in repr(described)


def test_package_named_like_the_framework():
    extra = type("Extra", (Shared,), {"__module__": "PyOrchestrateExtras.agents"})
    assert user_classes(extra) == (extra, Shared)


def test_a_mixin_after_the_template_is_not_used():
    class Service:
        def setup(self) -> None:
            return None

        def stop(self) -> None:
            return None

        def on_close(self) -> None:
            return None

        def helper(self) -> None:
            return None

    class After(Shared, Service):
        pass

    # What Python takes when the agent runs.
    assert After.setup is not Service.setup and After.stop is not Service.stop
    statuses = {name: step.status for name, step in steps_of(After).items()}
    assert statuses == {
        "setup": "template",
        "runner": "written",
        "on_stop": "template",
        "on_close": "template",
    }
    assert set(methods_of(After)) == {"helper"}
    assert describe_agent_class(After).bases == ("Shared", "Service")


def test_a_module_named_like_one_of_the_standard_library(tmp_path, monkeypatch):
    (tmp_path / "sched.py").write_text(
        "from PyOrchestrate.core.agent import PeriodicThreadAgent\n"
        "class Worker(PeriodicThreadAgent):\n"
        "    def runner(self): pass\n"
        "class Empty(Worker): pass\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "sched", raising=False)
    worker, empty = (getattr(import_module("sched"), n) for n in ("Worker", "Empty"))
    assert steps_of(worker)["runner"].status == "written"
    assert user_classes(empty) == (empty, worker)
    assert describe_agent_class(empty).file == "sched.py"
    monkeypatch.delitem(sys.modules, "sched")


def test_classes_of_the_standard_library_are_not_the_users():
    class Listed(Shared, UserDict):
        pass

    assert user_classes(Listed) == (Listed, Shared)
    # Made by `type()`, a class with an abstract base says it is from `abc`.
    made = type("Made", (Shared,), {})
    assert made.__module__ == "abc" and user_classes(made) == (made, Shared)
    assert describe_agent_class(made).file is None
    made = type("Made", (Shared,), {"runner": Shared.runner})
    assert describe_agent_class(made).file == "test_agent_description.py"


def test_long_docstring_is_cut():
    long = type("Long", (Shared,), {"__doc__": "a" * 5000})
    assert describe_agent_class(long).doc == "a" * 4000 + "…"


def test_inherited_docstrings_are_not_its_own():
    assert describe_agent_class(Leaf).doc is None
    assert steps_of(Overrides)["runner"].method.doc is None


def test_annotations_as_text():
    class Quoted(Shared):
        def guess(self, hint: "Missing", limit: "Missing" = None) -> "Unknown":  # type: ignore[name-defined]  # noqa: F821
            return None

        def own(self, other: Probe | None) -> list[Probe]:
            return []

    methods = methods_of(Quoted)
    assert methods["guess"].signature == "(hint: Missing, limit: Missing = ...)"
    assert methods["guess"].returns == "Unknown"
    assert methods["own"].signature == "(other: Probe | None)"
    assert methods["own"].returns == "list[Probe]"


class Field:
    """Stands for the metadata of a library, which holds a value."""

    def __init__(self, default: object) -> None:
        self.default = default

    def __repr__(self) -> str:
        raise AssertionError("printed")


Token = TypeVar("Token")


class Box(Generic[Token]):
    pass


@pytest.mark.parametrize(
    ("annotation", "text"),
    [
        (Annotated[str, Field("s3cr3t")], "str"),
        (dict[str, Annotated[int, Field(1)]], "dict[str, int]"),
        (Annotated[str, Field("s3cr3t")] | None, "str | None"),
        (Optional[Probe], "Probe | None"),
        (List[int], "list[int]"),
        (Callable[[int, str], None], "Callable[[int, str], None]"),
        (Callable[..., Any], "Callable[..., Any]"),
        (tuple[int, ...], "tuple[int, ...]"),
        (Literal["fast", 3, None], "Literal['fast', 3, None]"),
        (Box[int], "Box[int]"),
        (Token, "Token"),
        (type[Probe], "type[Probe]"),
        # Python 3.13 defines it in `pathlib._local`.
        (Path, "pathlib.Path"),
        (dict[str, Path], "dict[str, pathlib.Path]"),
        (ForwardRef("Later"), "Later"),
        (Any, "Any"),
        (None, "None"),
        (Field("s3cr3t"), "Field(...)"),
        ("Missing | None", "Missing | None"),
    ],
)
def test_annotation_is_written_without_printing_objects(annotation, text):
    assert annotation_text(annotation, __name__) == text


def test_decorated_method_is_described():
    def logged(function):
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            return function(*args, **kwargs)

        return wrapper

    def read(self, channel: int) -> float:
        """Read it."""
        return 0.0

    line = read.__code__.co_firstlineno
    decorated = type("Decorated", (Shared,), {"read": logged(read)})
    method = methods_of(decorated)["read"]
    assert (method.signature, method.returns) == ("(channel: int)", "float")
    assert (method.doc, method.line) == ("Read it.", line)


@pytest.mark.parametrize("agent", TEMPLATES, ids=lambda cls: cls.__name__)
def test_table_matches_the_templates(agent):
    public = {
        name: value
        for cls in reversed(agent.__mro__)
        if cls.__module__.startswith("PyOrchestrate.")
        for name, value in vars(cls).items()
        if callable(value) and hasattr(value, "__code__") and not name.startswith("_")
    }
    final = {name for name, value in public.items() if hasattr(value, "__final__")}
    template = template_of(agent)
    hooks = {hook.name for hook in template.hooks}
    not_hooks = {
        "send_message",
        "call_service",
        "report_progress",
        "report_state",
        "setup_logger",
        "wait_for_stop",
    }
    assert hooks == set(public) - final - not_hooks
    assert {hook.name for hook in template.hooks if hook.required} == set(
        agent.__abstractmethods__
    )
    assert set(template.managed) == final - {"validate_config"}


@pytest.mark.parametrize("agent", TEMPLATES, ids=lambda cls: cls.__name__)
def test_setup_tells_what_to_use_it_for(agent):
    setup = next(hook for hook in template_of(agent).hooks if hook.name == "setup")
    assert setup.summary == (
        "Called once, before the work starts. Override it to initialize what the "
        "agent needs."
    )


def test_a_class_without_a_template_is_refused():
    with pytest.raises(TypeError, match="not an agent"):
        describe_agent_class(dict)


class Disk(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        path: str = "/"
        token: str
        execution_interval: float = 5.0
        retries = 3

        def helper(self) -> None:
            return None

    config: Config
    latest: float | None = None
    _seen: "Missing"  # type: ignore[name-defined]  # noqa: F821

    def runner(self) -> None:
        super().runner()


def settings_of(cls: type) -> dict[str, Setting]:
    return {setting.name: setting for setting in describe_agent_class(cls).settings}


def test_settings_tell_where_they_come_from():
    settings = settings_of(Disk)
    assert settings["path"] == Setting("path", "str", None, True, "own", "Config")
    assert settings["token"] == Setting("token", "str", None, False, "own", "Config")
    assert settings["retries"] == Setting("retries", None, None, True, "own", "Config")
    assert settings["execution_interval"] == Setting(
        "execution_interval", "float", None, True, "changed", "Periodic"
    )
    assert settings["limit"] == Setting(
        "limit", "int", "-1", False, "template", "Looping"
    )
    assert settings["delay_compensation"].default == "false"
    assert settings["logger_config"].default is None
    assert settings["logger_config"].declared_by == "Base"
    assert settings["logger_config"].type == "LoggerConfig"
    assert list(settings) == [
        "path",
        "token",
        "retries",
        "execution_interval",
        "delay_compensation",
        "limit",
        "min_interval",
        "logger_config",
        "validation_policy",
    ]


class Feed(AsyncThreadAgent):
    """Follows a feed."""

    class Config(AsyncThreadAgent.Config):
        host = "localhost"

    config: Config

    async def routine(self) -> None:
        """Read it."""


def test_an_async_agent_is_described():
    description = describe_agent_class(Feed)

    assert (description.template, description.bases) == ("Async", ())
    assert (description.managed, description.methods) == (
        ("run", "stop", "execute"),
        (),
    )
    assert [(step.name, step.status) for step in description.life_cycle] == [
        ("setup", "template"),
        ("routine", "written"),
        ("on_stop", "template"),
        ("on_close", "template"),
    ]
    assert {item.name: item.declared_by for item in description.settings} == {
        "host": "Config",
        "logger_config": "Base",
        "validation_policy": "Base",
    }
    assert description.checks == ()


class Reader(ConsumerThreadAgent[bytes]):
    """Reads a queue."""

    class Config(ConsumerThreadAgent.Config):
        limit = 3

    config: Config

    def receive(self, timeout: float) -> bytes | None:
        return None

    def handle(self, message: bytes) -> None: ...

    def failed(self, message: bytes, error: Exception) -> None: ...


def test_a_consumer_is_described():
    description = describe_agent_class(Reader)

    assert (description.template, description.bases) == ("Consumer", ())
    assert description.methods == ()
    steps = {step.name: step for step in description.life_cycle}
    assert list(steps) == [
        *("setup", "receive", "handle", "done", "failed"),
        *("on_stop", "on_close"),
    ]
    written = {name for name, step in steps.items() if step.status == "written"}
    assert written == {"receive", "handle", "failed"}
    assert {name for name, step in steps.items() if step.repeats} == {
        *("receive", "handle", "done", "failed")
    }
    settings = settings_of(Reader)
    assert settings["receive_timeout"] == Setting(
        "receive_timeout", "float", "0.5", False, "template", "Consumer"
    )
    assert settings["limit"] == Setting(
        "limit", "int", None, True, "changed", "Consumer"
    )
    assert list(settings) == [
        *("limit", "receive_timeout"),
        *("logger_config", "validation_policy"),
    ]


def test_a_setting_the_user_computes_has_no_default_of_the_template():
    class Computed(Shared):
        class Config(PeriodicThreadAgent.Config):
            @property
            def execution_interval(self) -> float:  # type: ignore[override]
                return 30

        config: Config

    class Given(Shared):
        class Config(PeriodicThreadAgent.Config):
            def __init__(self, **options: Any) -> None:
                super().__init__(**{"execution_interval": 30, **options})

        config: Config

    for cls in (Computed, Given):
        assert settings_of(cls)["execution_interval"] == Setting(
            "execution_interval", "float", None, True, "changed", "Periodic"
        )
        assert settings_of(cls)["limit"].default == "-1"


def test_settings_of_a_pool():
    class Pool(PoolThreadAgent):
        pass

    settings = settings_of(Pool)
    assert settings["workloads"].declared_by == "Pool"
    assert settings["workloads"].default == "null"
    assert settings["config_maps"].default is None


def test_config_defined_elsewhere():
    class SharedConfig(PeriodicThreadAgent.Config):
        zone: str = "a"

    class Assigned(Shared):
        Config = SharedConfig

    class Alias(Shared):
        Config = PeriodicThreadAgent.Config

    zone = settings_of(Assigned)["zone"]
    assert (zone.origin, zone.declared_by) == ("own", "SharedConfig")
    assert {setting.origin for setting in settings_of(Alias).values()} == {"template"}


def test_attributes_have_no_value():
    assert describe_agent_class(Disk).attributes == (
        NamedType("latest", "float | None"),
        NamedType("_seen", "Missing"),
    )


def test_plugins_have_no_value():
    class Sender(Shared):
        class Plugin(PeriodicThreadAgent.Plugin):
            zmq = ZeroMQPushPull("tcp://127.0.0.1:5998", PUSH)
            other = None

        plugin: Plugin

    class Silent(Sender):
        class Plugin(Sender.Plugin):
            zmq = None  # type: ignore[assignment]

    assert describe_agent_class(Sender).plugins == (NamedType("zmq", "ZeroMQPushPull"),)
    assert describe_agent_class(Sender).attributes == ()
    assert describe_agent_class(Silent).plugins == ()


def test_no_value_of_the_user_comes_out():
    secret = "s3cr3t"

    class Leaky(Shared):
        class Config(PeriodicThreadAgent.Config):
            token: str = secret
            execution_interval: float = secret  # type: ignore[assignment]
            nested = {"key": [secret]}

        class Plugin(PeriodicThreadAgent.Plugin):
            zmq = ZeroMQPushPull(f"tcp://{secret}:1", PUSH)

        config: Config
        plugin: Plugin
        password: str = secret
        other = secret

        def login(self, *, password: str = secret, **options: str) -> None:
            return None

        @capability(description="Log in again")
        def again(self, password: str = secret) -> None:
            return None

    text = json.dumps(asdict(describe_agent_class(Leaky)))
    assert "login" in text and "token" in text and "zmq" in text
    assert secret not in text


def test_nothing_of_the_user_is_run():
    class Explodes:
        def __get__(self, instance: object, owner: type | None = None) -> None:
            raise AssertionError("evaluated")

        # Without it the framework takes a descriptor for a method.
        def __set__(self, instance: object, value: object) -> None:
            raise AssertionError("written")

    class Guarded(Shared):
        class Config(PeriodicThreadAgent.Config):
            lazy = Explodes()

            def __init__(self) -> None:
                raise AssertionError("built")

        class Plugin(PeriodicThreadAgent.Plugin):
            lazy = Explodes()

            def __init__(self) -> None:
                raise AssertionError("built")

        config: Config
        plugin: Plugin
        lazy = Explodes()

    described = describe_agent_class(Guarded)
    assert "lazy" in {setting.name for setting in described.settings}
