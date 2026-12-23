"""Named, versioned configuration for non-sensitive workload inputs."""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypeAlias

ConfigValue: TypeAlias = (
    "None | bool | int | float | str | list[ConfigValue] | dict[str, ConfigValue]"
)


@dataclass(frozen=True)
class ConfigMapSpec:
    """A named mapping of JSON-compatible configuration values."""

    name: str
    data: Mapping[str, ConfigValue]

    def __post_init__(self) -> None:
        if isinstance(self.data, Mapping):
            object.__setattr__(self, "data", dict(self.data))


@dataclass(frozen=True)
class ConfigMapRef:
    """Select a single key from a named ConfigMap."""

    name: str
    key: str


@dataclass(frozen=True)
class ConfigMapSnapshot:
    """Published map metadata without configuration values."""

    name: str
    version: int
    keys: tuple[str, ...]


@dataclass(frozen=True)
class PreparedConfigMap:
    name: str
    canonical_json: str


@dataclass(frozen=True)
class AcceptedConfigMap:
    prepared: PreparedConfigMap
    snapshot: ConfigMapSnapshot


def prepared_maps(
    accepted: Mapping[str, AcceptedConfigMap],
) -> dict[str, PreparedConfigMap]:
    """Return the content of published ConfigMaps, as workloads resolve it."""
    return {name: item.prepared for name, item in accepted.items()}


def validate_label(value: str, field: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(
            f"{field} must be a nonempty string without surrounding whitespace"
        )


def _validate_value(value: object, path: str, ancestors: set[int]) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if isinstance(value, float) and type(value) is float:
        if not math.isfinite(value):
            raise ValueError(f"{path} must be finite")
        return
    if type(value) not in (dict, list):
        raise ValueError(f"{path} must be a JSON value")
    if id(value) in ancestors:
        raise ValueError(f"{path} contains a cycle")
    ancestors.add(id(value))
    if type(value) is dict:
        for key, item in value.items():
            validate_label(key, f"{path} key {key!r}")
            _validate_value(item, f"{path}.{key}", ancestors)
    if type(value) is list:
        for index, item in enumerate(value):
            _validate_value(item, f"{path}[{index}]", ancestors)
    ancestors.remove(id(value))


def prepare_config_map(spec: ConfigMapSpec) -> PreparedConfigMap:
    if not isinstance(spec, ConfigMapSpec):
        raise ValueError("spec must be a ConfigMapSpec")
    validate_label(spec.name, "name")
    if not isinstance(spec.data, Mapping):
        raise ValueError("data must be a mapping")
    data = dict(spec.data)
    try:
        _validate_value(data, "data", set())
        payload = json.dumps(
            data, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except RecursionError as error:
        raise ValueError("data is nested too deeply") from error
    return PreparedConfigMap(spec.name, payload)


def resolve_map_value(
    maps: Mapping[str, PreparedConfigMap],
    decoded: dict[str, dict[str, ConfigValue]],
    ref: ConfigMapRef,
    source: str,
) -> ConfigValue:
    validate_label(ref.name, f"{source} name")
    validate_label(ref.key, f"{source} key")
    if (prepared := maps.get(ref.name)) is None:
        raise ValueError(f"{source}: ConfigMap does not exist")
    if ref.name not in decoded:
        decoded[ref.name] = json.loads(prepared.canonical_json)
    data = decoded[ref.name]
    if ref.key not in data:
        raise ValueError(f"{source}: key does not exist")
    return data[ref.key]
