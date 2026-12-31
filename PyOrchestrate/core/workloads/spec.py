"""Declarative workload inputs and validation at the application boundary."""

from collections.abc import Mapping, Sequence
import inspect
import json
import math
import pickle
from multiprocessing.process import BaseProcess
from threading import Thread
from copy import deepcopy
from dataclasses import dataclass, field, fields, is_dataclass, replace
from enum import Enum
from pathlib import PurePath
from types import UnionType
from typing import Any, Literal, TypeAlias, Union, get_args, get_origin, get_type_hints

from PyOrchestrate.core.agent.base_agent import (
    AgentProtocol,
    BaseAgent,
)
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.plugins.plugin_protocols import PluginProtocol
from PyOrchestrate.core.base.base import BaseClass, _as_serializable, _is_setting
from PyOrchestrate.core.utilities.validation import ConfigValidationError
from PyOrchestrate.core.workloads.config_map import (
    ConfigMapRef,
    ConfigMapSpec,
    ConfigValue,
    PreparedConfigMap,
    prepare_config_map,
    resolve_map_value,
)


@dataclass(frozen=True)
class AgentTemplate:
    """Agent class and optional typed inputs, copied for each attempt."""

    agent_class: type[AgentProtocol]
    config: BaseClass.Config | None = None
    plugin: BaseClass.Plugin | None = None
    config_refs: Mapping[str, ConfigMapRef] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.config_refs, Mapping):
            object.__setattr__(self, "config_refs", dict(self.config_refs))


def _as_template(
    template: AgentTemplate | type[AgentProtocol],
    config: BaseClass.Config | None,
    plugin: BaseClass.Plugin | None,
    config_refs: Mapping[str, ConfigMapRef] | None,
) -> AgentTemplate:
    if isinstance(template, type):
        return AgentTemplate(template, config, plugin, config_refs)
    given = config is not None or plugin is not None or config_refs is not None
    if given and isinstance(template, AgentTemplate):
        raise ValueError(
            "config, plugin and config_refs go with an agent class: "
            "an AgentTemplate has its own"
        )
    return template


JobStart: TypeAlias = Literal["auto", "manual"]


def _as_names(names: Sequence[str]) -> Sequence[str]:
    """Copy a list of names; `prepare_spec` refuses anything else, as it is."""
    return tuple(names) if isinstance(names, (list, tuple)) else names


# The two specs write their own __init__ because it takes more than the field
# holds: whoever reads ``template`` always finds an AgentTemplate.
@dataclass(frozen=True, init=False)
class DeploymentSpec:
    """Maintain the specified number of replicas of an agent.

    Args:
        name: The name of the workload.
        template: The agent class, or an `AgentTemplate` that several workloads
            share.
        replicas: How many replicas to keep. One by default.
        depends_on: The names of the workloads that a replica waits for before it
            starts: a Deployment until one of its replicas is ready, a Job until it
            has succeeded once.
        config: The configuration of the agent. The defaults of the class if None.
        plugin: The plugins of the agent. Those of the class if None.
        config_refs: The ConfigMap key that each of these Config fields is taken from.
        description: What the workload is for, in a few words, for the people and the
            AI clients that read it. It changes nothing in how the workload runs.

    Raises:
        ValueError: If an `AgentTemplate` comes with a ``config``, a ``plugin`` or
            ``config_refs``: it has its own.
    """

    name: str
    template: AgentTemplate
    replicas: int = 1
    depends_on: tuple[str, ...] = ()
    description: str | None = None

    def __init__(
        self,
        name: str,
        template: AgentTemplate | type[AgentProtocol],
        replicas: int = 1,
        depends_on: Sequence[str] = (),
        *,
        config: BaseClass.Config | None = None,
        plugin: BaseClass.Plugin | None = None,
        config_refs: Mapping[str, ConfigMapRef] | None = None,
        description: str | None = None,
    ) -> None:
        object.__setattr__(self, "name", name)
        owned = _as_template(template, config, plugin, config_refs)
        object.__setattr__(self, "template", owned)
        object.__setattr__(self, "replicas", replicas)
        object.__setattr__(self, "depends_on", _as_names(depends_on))
        object.__setattr__(self, "description", description)


@dataclass(frozen=True, init=False)
class JobSpec:
    """Run an agent to its end, one attempt at a time up to the attempt limit.

    Args:
        name: The name of the workload.
        template: The agent class, or an `AgentTemplate` that several workloads
            share.
        max_attempts: The most attempts a run makes before it fails.
        start: ``"auto"`` to run the Job as soon as it is defined, ``"manual"`` to
            wait for `Orchestrator.run_job`.
        depends_on: The names of the workloads that an attempt waits for before it
            starts, as in a `DeploymentSpec`. The Job fails without an attempt if one
            of them is a Job that ended without ever succeeding.
        config: The configuration of the agent, as in a `DeploymentSpec`.
        plugin: The plugins of the agent, as in a `DeploymentSpec`.
        config_refs: The ConfigMap references, as in a `DeploymentSpec`.
        description: What the Job is for, as in a `DeploymentSpec`.

    Raises:
        ValueError: As in a `DeploymentSpec`.
    """

    name: str
    template: AgentTemplate
    max_attempts: int = 1
    start: JobStart = "auto"
    depends_on: tuple[str, ...] = ()
    description: str | None = None

    def __init__(
        self,
        name: str,
        template: AgentTemplate | type[AgentProtocol],
        max_attempts: int = 1,
        start: JobStart = "auto",
        depends_on: Sequence[str] = (),
        *,
        config: BaseClass.Config | None = None,
        plugin: BaseClass.Plugin | None = None,
        config_refs: Mapping[str, ConfigMapRef] | None = None,
        description: str | None = None,
    ) -> None:
        object.__setattr__(self, "name", name)
        owned = _as_template(template, config, plugin, config_refs)
        object.__setattr__(self, "template", owned)
        object.__setattr__(self, "max_attempts", max_attempts)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "depends_on", _as_names(depends_on))
        object.__setattr__(self, "description", description)


WorkloadSpec: TypeAlias = DeploymentSpec | JobSpec


@dataclass(frozen=True)
class Declaration:
    """What the author of a template chose, apart from the class defaults."""

    values: Mapping[str, ConfigValue]
    """The Config fields that plain data can set again."""
    refs: Mapping[str, ConfigMapRef]
    """The Config fields taken from a ConfigMap; they win over the others."""
    code_only: Mapping[str, str | None] = field(compare=False)
    """The Config fields only code can set, as JSON text for a person to read.

    None when the value cannot be told from a default, which may be a secret.
    Not compared: the text of an object may hold its memory address.
    """
    base: AgentTemplate | None = field(default=None, compare=False)
    """The class with the settings only code can make, or None without any."""
    opaque: bool = False
    """Whether the Config is kept whole, so data cannot set any of its fields.

    Its settings cannot be told from the defaults, or do not rebuild it: it may
    require arguments, be of a subclass, or compute some fields from others.
    """


@dataclass(frozen=True)
class PreparedSpec:
    spec: WorkloadSpec
    template_key: tuple[object, ...]
    config_maps: tuple[PreparedConfigMap, ...] = ()
    """The ConfigMaps the settings were read from."""
    declaration: Declaration | None = None
    """What the author chose, with the references in place of their values."""
    source: JobSpec | None = field(default=None, compare=False)
    """What was applied, references included, to run a Job; None for a Deployment."""
    definition_key: tuple[object, ...] | None = field(default=None, compare=False)
    """What the author of a Job chose in its template; None for a Deployment.

    Unlike ``template_key`` it has the references in place of their values.
    """

    def revision(self, number: int) -> "TemplateRevision":
        return TemplateRevision(number, self.spec.template, self.template_key)


@dataclass(frozen=True)
class TemplateRevision:
    """Privately owned launch inputs pinned to a workload instance."""

    number: int
    template: AgentTemplate
    template_key: tuple[object, ...]

    def copy_inputs(self) -> tuple[BaseClass.Config, BaseClass.Plugin]:
        assert self.template.config is not None and self.template.plugin is not None
        return deepcopy((self.template.config, self.template.plugin))


def validate_count(field: str, value: int, minimum: int) -> None:
    if type(value) is not int or value < minimum:
        misplaced = isinstance(value, BaseClass.Config)
        hint = ": pass a Config as config=" if misplaced else ""
        raise ValueError(f"{field} must be an integer >= {minimum}{hint}")


def _settings(value, excluded: frozenset[str] = frozenset()):
    keys = {
        key
        for cls in type(value).__mro__
        for key, default in vars(cls).items()
        if not key.startswith("_") and _is_setting(default)
    }
    keys.update(vars(value))
    return {key: getattr(value, key) for key in keys if key not in excluded}


def _hides_state(kind: type) -> bool:
    """Tell whether instances hold what vars() misses: slots or a builtin's content."""
    size = (kind.__basicsize__, kind.__itemsize__)
    return size != (PluginProtocol.__basicsize__, PluginProtocol.__itemsize__)


def _key(value, field: str):
    kind = type(value)
    if value is None or kind in (bool, int, str, bytes):
        return kind, value
    if kind is float and math.isfinite(value):
        return kind, value
    if isinstance(value, Enum):
        return kind, value.name
    if isinstance(value, type):
        return type, value
    if isinstance(value, PurePath):
        return kind, str(value)
    if kind in (dict, list, tuple, set, frozenset):
        if kind is dict:
            return kind, frozenset(
                (_key(k, field), _key(v, f"{field}.{k}")) for k, v in value.items()
            )
        items = (_key(v, field) for v in value)
        return kind, frozenset(items) if kind in (set, frozenset) else tuple(items)
    if isinstance(value, (BaseClass.Config, BaseClass.Plugin)):
        return kind, _key(_settings(value), field)
    if is_dataclass(value):
        return kind, _key(
            {f.name: getattr(value, f.name) for f in fields(value)}, field
        )
    if not callable(value) and getattr(value, "__dict__", None):
        return kind, _key(vars(value), field)
    # A plugin may hold nothing at all.
    if (
        isinstance(value, PluginProtocol)
        and not callable(value)
        and not _hides_state(kind)
    ):
        return kind, _key(vars(value), field)
    raise ValueError(f"{field} contains an unsupported value of type {kind.__name__}")


def _check_pickle(value, field: str) -> None:
    try:
        pickle.dumps(value)
    except Exception as error:
        raise ValueError(f"{field} must support spawn: {error}") from error


def _materialize_defaults(
    value, seen: set[int], excluded: frozenset[str] = frozenset()
) -> None:
    if id(value) in seen or isinstance(value, (type, Enum, PurePath)):
        return
    seen.add(id(value))
    if isinstance(value, (BaseClass.Config, BaseClass.Plugin)):
        attributes = vars(value)
        for key, setting in _settings(value, excluded).items():
            if key not in attributes:
                setting = deepcopy(setting)
                attributes[key] = setting
            _materialize_defaults(setting, seen)
    elif isinstance(value, dict):
        for key, setting in value.items():
            _materialize_defaults(key, seen)
            _materialize_defaults(setting, seen)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for setting in value:
            _materialize_defaults(setting, seen)
    elif is_dataclass(value):
        for field in fields(value):
            _materialize_defaults(getattr(value, field.name), seen)
    elif not callable(value):
        _materialize_defaults(getattr(value, "__dict__", None), seen)


def _prepare_input(value, expected, field: str, excluded: frozenset[str] = frozenset()):
    try:
        if value is None:
            value = expected()
        if not isinstance(value, expected):
            raise ValueError(f"{field} must be a {expected.__qualname__}")
        owned = deepcopy(value)
        # Materialize class defaults so mutable settings belong to each copy.
        _materialize_defaults(owned, set(), excluded)
        return owned
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(f"{field} cannot be prepared: {error}") from error


_JSON_SCALARS = (type(None), bool, int, float, str)


def _supports_binding(annotation: Any) -> bool:
    if annotation is Any or annotation in _JSON_SCALARS:
        return True
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Literal:
        return bool(args) and all(type(value) in _JSON_SCALARS for value in args)
    if origin in (Union, UnionType):
        return all(_supports_binding(item) for item in args)
    if origin is list and len(args) == 1:
        return _supports_binding(args[0])
    if origin is dict and len(args) == 2 and args[0] is str:
        return _supports_binding(args[1])
    return False


def _matches_binding(value: Any, annotation: Any) -> bool:
    if annotation is Any:
        return True
    if annotation in _JSON_SCALARS:
        return type(value) is annotation
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Literal:
        return any(type(value) is type(item) and value == item for item in args)
    if origin in (Union, UnionType):
        return any(_matches_binding(value, item) for item in args)
    if origin is list:
        return type(value) is list and all(
            _matches_binding(item, args[0]) for item in value
        )
    if origin is dict:
        return type(value) is dict and all(
            type(key) is str and _matches_binding(item, args[1])
            for key, item in value.items()
        )
    return False


@dataclass(frozen=True)
class _Binding:
    field: str
    source: str
    annotation: Any
    value: ConfigValue

    def check(self, value: Any) -> None:
        if not _matches_binding(value, self.annotation):
            hint = ""
            if type(value) is int and _matches_binding(0.0, self.annotation):
                hint = ": write the integer as a decimal, such as 5.0"
            raise ValueError(f"{self.source}: expected {self.annotation}{hint}")


def _bindable_annotation(
    config_type: type[BaseClass.Config], field: str, source: str
) -> Any:
    """Return the annotation of a Config field that plain data may set."""
    try:
        hints = get_type_hints(config_type, include_extras=True)
    except Exception as error:
        raise ValueError(
            f"{source}: cannot resolve config annotations: {error}"
        ) from error
    default = inspect.getattr_static(config_type, field, None)
    if field not in hints or hasattr(type(default), "__get__"):
        raise ValueError(f"{source}: target must be a declared instance field")
    if not _supports_binding(hints[field]):
        raise ValueError(f"{source}: unsupported annotation {hints[field]}")
    return hints[field]


def has_defaults(config_type: type[BaseClass.Config]) -> bool:
    """Tell whether a Config can be built without arguments, as data needs."""
    try:
        config_type()
    except Exception:
        return False
    return True


def bindable_fields(config_type: type[BaseClass.Config]) -> dict[str, Any]:
    """Return the annotation of every public Config field that data may set."""
    if not has_defaults(config_type):
        return {}
    try:
        hints = get_type_hints(config_type, include_extras=True)
    except Exception:
        return {}  # Setting any field is refused too, with the reason.
    fields = {}
    for field in hints:
        if field.startswith("_"):
            continue
        try:
            fields[field] = _bindable_annotation(config_type, field, field)
        except ValueError:
            continue
    return fields


def _check_target(field: object, section: str) -> None:
    if type(field) is not str or not field.isidentifier() or field.startswith("_"):
        raise ValueError(f"{section} target {field!r} must be a public field")


def config_from_values(
    agent_class: type[AgentProtocol],
    values: Mapping[str, ConfigValue],
    base: BaseClass.Config | None = None,
) -> BaseClass.Config:
    """Build an agent's Config from data, with the type rules of ConfigMap values.

    Args:
        agent_class: The agent the Config belongs to.
        values: The fields to set.
        base: The Config to start from, left unchanged; the defaults if None.
    """
    if not isinstance(agent_class, type) or not issubclass(agent_class, BaseAgent):
        raise ValueError("agent_class must be a concrete thread or process agent")
    config_type = agent_class.Config
    config = config_type() if base is None else deepcopy(base)
    for field, value in values.items():
        _check_target(field, "config")
        source = f"config.{field}"
        annotation = _bindable_annotation(config_type, field, source)
        _Binding(field, source, annotation, value).check(value)
        _assign(config, field, value)
    return config


def _assign(config: BaseClass.Config, name: str, value: Any) -> None:
    setattr(config, name, deepcopy(value))


def with_settings(
    agent_class: type[AgentProtocol],
    settings: Mapping[str, Any],
    base: BaseClass.Config | None,
) -> BaseClass.Config:
    """Return a copy of a Config, or of the defaults, with fields of any type."""
    config = getattr(agent_class, "Config")() if base is None else deepcopy(base)
    for name, value in settings.items():
        _assign(config, name, value)
    return config


def _own_settings(config: BaseClass.Config) -> dict[str, Any]:
    return dict(vars(config))


def _same_setting(one: Any, other: Any) -> bool:
    try:
        return _key(one, "config") == _key(other, "config")
    except ValueError:
        return False


def _is_plain(config_type: type[BaseClass.Config], name: str, value: Any) -> bool:
    """Tell whether a manifest could set this field to this value."""
    try:
        _check_target(name, "config")
        if not _matches_binding(value, _bindable_annotation(config_type, name, name)):
            return False
        prepare_config_map(ConfigMapSpec("config", {name: value}))
    except ValueError:
        return False
    return True


def _holds_config(value: Any, depth: int = 0) -> bool:
    if isinstance(value, (BaseClass.Config, BaseClass.Plugin)):
        return True
    if depth == 8:  # Deeper than anything a person would read.
        return True
    if isinstance(value, dict):
        return any(_holds_config(item, depth + 1) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_holds_config(item, depth + 1) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        return any(
            _holds_config(getattr(value, item.name), depth + 1)
            for item in fields(value)
        )
    return False


def render_setting(value: Any) -> str | None:
    """Return a setting as JSON text for a person to read, or None.

    It only informs, so an odd object must not refuse a workload. A Config inside
    the value is not shown: its defaults cannot be told from the choices.
    """
    try:
        if _holds_config(value):
            return None
        return json.dumps(_as_serializable(value), ensure_ascii=False)
    except Exception:
        return None


def _whole_config(
    template: AgentTemplate, config: BaseClass.Config, refs: Mapping[str, ConfigMapRef]
) -> Declaration:
    """Describe a Config whose settings cannot be taken apart."""
    names = [name for name in _own_settings(config) if name not in refs]
    return Declaration(
        {},
        refs,
        {name: None for name in names if not name.startswith("_")},
        AgentTemplate(template.agent_class, config, template.plugin),
        opaque=True,
    )


def _refuse_computed(
    config_type: type[BaseClass.Config],
    chosen: Mapping[str, Any],
    initial: Mapping[str, Any],
) -> None:
    """Raise if the constructor computes a field from one of the chosen ones.

    Setting only the first later would leave the other out of date.
    """
    if config_type.__init__ in (BaseClass.Config.__init__, object.__init__):
        return
    again = _own_settings(config_type())
    # What differs between two defaults, such as an id, says nothing.
    steady = {
        name: value
        for name, value in initial.items()
        if name in again and _same_setting(value, again[name])
    }
    for chosen_name, chosen_value in chosen.items():
        try:
            built = _own_settings(config_type(**{chosen_name: deepcopy(chosen_value)}))
        except Exception:
            continue  # Not an argument, or not one that works alone.
        for name, value in steady.items():
            if name != chosen_name and not (
                name in built and _same_setting(value, built[name])
            ):
                raise ValueError(f"{name} is computed from {chosen_name}")


def _take_apart(
    template: AgentTemplate, config: BaseClass.Config, refs: Mapping[str, ConfigMapRef]
) -> Declaration:
    """Separate the settings from the defaults of a Config with plain behavior."""
    agent_class = template.agent_class
    config_type: type[BaseClass.Config] = getattr(agent_class, "Config")
    base = config_type()
    initial = _own_settings(base)
    values: dict[str, ConfigValue] = {}
    code: dict[str, Any] = {}
    for name, value in _own_settings(config).items():
        if name in refs or (name in initial and _same_setting(value, initial[name])):
            continue
        plain = _is_plain(config_type, name, value)
        (values if plain else code)[name] = value
    _refuse_computed(config_type, {**values, **code}, initial)
    for name, value in code.items():
        _assign(base, name, value)
    rebuilt = config_from_values(agent_class, values, base)
    ignored = frozenset(refs)
    if type(rebuilt) is not type(config) or not _same_setting(
        _settings(rebuilt, ignored), _settings(config, ignored)
    ):
        raise ValueError("the Config is not the sum of its settings")
    kept = None
    if code or template.plugin is not None:
        kept = AgentTemplate(agent_class, base if code else None, template.plugin)
    shown = {
        name: render_setting(value)
        for name, value in code.items()
        if not name.startswith("_")
    }
    return Declaration(deepcopy(values), refs, shown, kept)


def _owned(template: AgentTemplate) -> AgentTemplate:
    """Copy a template, so that nothing changes it through the caller's objects."""
    return replace(
        template, config=deepcopy(template.config), plugin=deepcopy(template.plugin)
    )


def describe_template(template: AgentTemplate) -> Declaration:
    """Separate the settings a template makes from the defaults of its class."""
    refs = dict(template.config_refs or {})
    owned = _owned(template)
    if owned.config is None:
        kept = owned if owned.plugin is not None else None
        return Declaration({}, refs, {}, kept and replace(kept, config_refs=None))
    try:
        return _take_apart(owned, owned.config, refs)
    except Exception:  # Any behavior is legal in a Config, which is user code.
        return _whole_config(owned, owned.config, refs)


def same_values(
    one: Mapping[str, ConfigValue], other: Mapping[str, ConfigValue]
) -> bool:
    """Tell whether two groups of settings are the same, types included.

    In Python ``1`` equals ``1.0`` and ``True``, but they are not the same setting.
    """
    return _same_setting(dict(one), dict(other))


def _definition_key(template: AgentTemplate) -> tuple[object, ...]:
    """Identify what a template chooses, whatever the ConfigMaps hold.

    A Config counts with the settings it has, never compared with the defaults: a
    constructor may take one from the date, and tomorrow's is another.
    """
    refs = template.config_refs or {}
    own = _own_settings(template.config) if template.config is not None else {}
    chosen = {name: value for name, value in own.items() if name not in refs}
    return (
        template.agent_class,
        # A Config that sets nothing chooses what no Config does.
        (type(template.config), _key(chosen, "config")) if chosen else None,
        frozenset(refs.items()),
        None if template.plugin is None else _key(template.plugin, "plugin"),
    )


def _resolve_bindings(
    config_type: type[BaseClass.Config],
    refs: Mapping[str, ConfigMapRef] | None,
    maps: Mapping[str, PreparedConfigMap],
) -> tuple[list[_Binding], tuple[PreparedConfigMap, ...]]:
    if refs is None:
        return [], ()
    if not isinstance(refs, Mapping):
        raise ValueError("config_refs must be a mapping")
    bindings: list[_Binding] = []
    used: dict[str, PreparedConfigMap] = {}
    decoded: dict[str, dict[str, ConfigValue]] = {}
    for field, ref in refs.items():
        _check_target(field, "config_refs")
        if not isinstance(ref, ConfigMapRef):
            raise ValueError(f"config.{field}: expected a ConfigMapRef")
        source = f"config.{field} from ConfigMap {ref.name!r} key {ref.key!r}"
        annotation = _bindable_annotation(config_type, field, source)
        value = resolve_map_value(maps, decoded, ref, source)
        binding = _Binding(field, source, annotation, value)
        binding.check(value)
        bindings.append(binding)
        used[ref.name] = maps[ref.name]
    return bindings, tuple(used.values())


def resolve_refs(
    agent_class: type[AgentProtocol],
    refs: Mapping[str, ConfigMapRef],
    maps: Mapping[str, PreparedConfigMap],
) -> dict[str, ConfigValue]:
    """Return the values the references give now, without the unusable ones."""
    found: dict[str, ConfigValue] = {}
    for name, ref in refs.items():
        try:
            bindings, _ = _resolve_bindings(
                getattr(agent_class, "Config"), {name: ref}, maps
            )
        except ValueError:
            continue
        found[name] = bindings[0].value
    return found


def _check_depends_on(names: object) -> tuple[str, ...]:
    """Return the names a workload depends on, each of them once."""
    if isinstance(names, str):
        raise ValueError(f"depends_on must be a list of names: write [{names!r}]")
    if not isinstance(names, tuple):
        raise ValueError("depends_on must be a list of names")
    for name in names:
        if not isinstance(name, str) or not name or name.strip() != name:
            raise ValueError(
                "depends_on must hold nonempty names without surrounding whitespace"
            )
    return tuple(dict.fromkeys(names))


def _check_description(text: object) -> str | None:
    """Return what a workload is for, without the space around it."""
    if text is None:
        return None
    if not isinstance(text, str) or not text.strip():
        raise ValueError("description must be a nonempty text, or None")
    return text.strip()


def _prepare_template(
    template: AgentTemplate,
    cls: type[BaseAgent],
    maps: Mapping[str, PreparedConfigMap],
    process: bool,
) -> tuple[AgentTemplate, tuple[object, ...], tuple[PreparedConfigMap, ...]]:
    bindings, used = _resolve_bindings(cls.Config, template.config_refs, maps)
    config = _prepare_input(
        template.config,
        cls.Config,
        "config",
        frozenset(item.field for item in bindings),
    )
    plugin = _prepare_input(template.plugin, cls.Plugin, "plugin")
    for item in bindings:
        _assign(config, item.field, item.value)
    try:
        config._validate()
    except ConfigValidationError as error:
        sources = ", ".join(item.source for item in bindings)
        context = f" ({sources})" if sources else ""
        raise ValueError(f"config{context}: {error}") from error
    except Warning:
        pass
    for item in bindings:
        item.check(getattr(config, item.field))
    if process:
        _check_pickle(config, "config")
        _check_pickle(plugin, "plugin")
    key = (cls, _key(config, "config"), _key(plugin, "plugin"))
    return AgentTemplate(cls, config, plugin), key, used


def prepare_spec(
    spec: WorkloadSpec, *, config_maps: Mapping[str, PreparedConfigMap] | None = None
) -> PreparedSpec:
    """Validate a workload and take independent ownership of its template."""
    if not isinstance(spec, (DeploymentSpec, JobSpec)):
        raise ValueError("spec must be a DeploymentSpec or JobSpec")
    if (
        not isinstance(spec.name, str)
        or not spec.name
        or spec.name.strip() != spec.name
    ):
        raise ValueError("name must be nonempty and have no surrounding whitespace")
    if isinstance(spec, DeploymentSpec):
        validate_count("replicas", spec.replicas, 0)
    else:
        validate_count("max_attempts", spec.max_attempts, 1)
        if spec.start not in get_args(JobStart):
            raise ValueError("start must be 'auto' or 'manual'")
    spec = replace(
        spec,
        depends_on=_check_depends_on(spec.depends_on),
        description=_check_description(spec.description),
    )
    if not isinstance(spec.template, AgentTemplate):
        raise ValueError("template must be an agent class or an AgentTemplate")
    cls = spec.template.agent_class
    if (
        not isinstance(cls, type)
        or not issubclass(cls, BaseAgent)
        or not issubclass(cls, (Thread, BaseProcess))
        or inspect.isabstract(cls)
    ):
        raise ValueError("agent_class must be a concrete thread or process agent")
    try:
        collect_capabilities(cls)
    except TypeError as error:
        raise ValueError(f"agent_class: {error}") from error
    applied = spec
    if spec.template.config is None:
        # Built once: a constructor may draw a random or a current value.
        try:
            config = getattr(cls, "Config")()
        except Exception as error:
            raise ValueError(f"config cannot be prepared: {error}") from error
        spec = replace(spec, template=replace(spec.template, config=config))
    process = issubclass(cls, BaseProcess)
    if process:
        _check_pickle(cls, "agent_class")
    template, key, used = _prepare_template(
        spec.template, cls, config_maps or {}, process
    )
    prepared = PreparedSpec(replace(spec, template=template), key, used)
    if isinstance(applied, JobSpec):
        # As applied: the defaults of a Config built here are nobody's choice.
        source = replace(applied, template=_owned(applied.template))
        return replace(
            prepared,
            declaration=describe_template(source.template),
            source=source,
            definition_key=_definition_key(source.template),
        )
    return replace(prepared, declaration=describe_template(spec.template))
