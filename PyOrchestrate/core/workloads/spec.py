"""Declarative workload inputs and validation at the application boundary."""

import inspect
import math
import pickle
from multiprocessing.process import BaseProcess
from threading import Thread
from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass, replace
from enum import Enum
from pathlib import PurePath
from typing import TypeAlias

from PyOrchestrate.core.agent.base_agent import (
    AgentProtocol,
    BaseAgent,
)
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.base.base import BaseClass, _is_setting
from PyOrchestrate.core.utilities.validation import ConfigValidationError


@dataclass(frozen=True)
class AgentTemplate:
    """Agent class and optional typed inputs, copied for each attempt."""

    agent_class: type[AgentProtocol]
    config: BaseClass.Config | None = None
    plugin: BaseClass.Plugin | None = None


@dataclass(frozen=True)
class DeploymentSpec:
    """Maintain the specified number of replicas of a template."""

    name: str
    template: AgentTemplate
    replicas: int


@dataclass(frozen=True)
class JobSpec:
    """Execute one attempt at a time until success or the attempt limit."""

    name: str
    template: AgentTemplate
    max_attempts: int = 1


WorkloadSpec: TypeAlias = DeploymentSpec | JobSpec


@dataclass(frozen=True)
class PreparedSpec:
    spec: WorkloadSpec
    template_key: tuple[object, ...]

    def copy_inputs(self) -> tuple[BaseClass.Config, BaseClass.Plugin]:
        template = self.spec.template
        assert template.config is not None and template.plugin is not None
        return deepcopy((template.config, template.plugin))


def validate_count(field: str, value: int, minimum: int) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")


def _settings(value):
    keys = {
        key
        for cls in type(value).__mro__
        for key, default in vars(cls).items()
        if not key.startswith("_") and _is_setting(default)
    }
    keys.update(k for k in vars(value) if k != "_custom_attr")
    keys.update(value._custom_attr)
    return {key: getattr(value, key) for key in keys}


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
    raise ValueError(f"{field} contains an unsupported value of type {kind.__name__}")


def _check_pickle(value, field: str) -> None:
    try:
        pickle.dumps(value)
    except Exception as error:
        raise ValueError(f"{field} must support spawn: {error}") from error


def _materialize_defaults(value, seen: set[int]) -> None:
    if id(value) in seen or isinstance(value, (type, Enum, PurePath)):
        return
    seen.add(id(value))
    if isinstance(value, (BaseClass.Config, BaseClass.Plugin)):
        attributes = vars(value)
        overrides = value._custom_attr
        for key, setting in _settings(value).items():
            if key not in attributes and key not in overrides:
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


def _prepare_input(value, expected, field: str, process: bool):
    try:
        if value is None:
            value = expected()
        if not isinstance(value, expected):
            raise ValueError(f"{field} must be a {expected.__qualname__}")
        owned = deepcopy(value)
        # Materialize class defaults so mutable settings belong to each copy.
        _materialize_defaults(owned, set())
        if process:
            _check_pickle(owned, field)
        return owned, _key(owned, field)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(f"{field} cannot be prepared: {error}") from error


def prepare_spec(spec: WorkloadSpec) -> PreparedSpec:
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
    if not isinstance(spec.template, AgentTemplate):
        raise ValueError("template must be an AgentTemplate")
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
    process = issubclass(cls, BaseProcess)
    if process:
        _check_pickle(cls, "agent_class")
    config, config_key = _prepare_input(
        spec.template.config, cls.Config, "config", process
    )
    plugin, plugin_key = _prepare_input(
        spec.template.plugin, cls.Plugin, "plugin", process
    )
    try:
        config._validate()
    except ConfigValidationError as error:
        raise ValueError(f"config: {error}") from error
    except Warning:
        pass
    return PreparedSpec(
        replace(spec, template=AgentTemplate(cls, config, plugin)),
        (cls, config_key, plugin_key),
    )
