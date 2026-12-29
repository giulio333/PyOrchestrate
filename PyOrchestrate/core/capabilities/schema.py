"""Type hints as JSON Schema, and the checks that go with them.

A capability's arguments and result cross a process boundary as JSON. This
module turns the supported type hints into a JSON Schema subset and validates
JSON values against the same hints, without any third-party validator.

Supported hints: ``str``, ``int``, ``float``, ``bool``, ``None``, ``list[T]``,
``dict[str, T]``, ``T | None``, ``Literal`` of ``str``/``int``/``bool``,
``TypedDict`` and dataclasses (recursively). Bare ``list`` and ``dict`` mean
"any JSON". ``bool`` is not accepted where ``int`` is expected, and ``int`` is
accepted where ``float`` is expected. Subclasses of ``int`` and ``float``, such
as ``IntEnum`` members or ``numpy.float64``, are accepted as their base type.
NaN and the infinities are refused everywhere: JSON has no such numbers.
"""

from __future__ import annotations

import dataclasses
import math
import types
import typing
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from PyOrchestrate.core.capabilities.errors import CapabilityError

__all__ = ["schema_for", "mismatch", "check_json", "from_json", "to_json"]

_NONE_TYPE = type(None)
_SCALARS: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    _NONE_TYPE: "null",
}


class _Invalid(Exception):
    """A value does not match its annotation; carries the path and the detail."""

    def __init__(self, path: str, detail: str) -> None:
        super().__init__(f"{path}: {detail}")
        self.path = path
        self.detail = detail


def _is_dataclass_type(annotation: Any) -> bool:
    return isinstance(annotation, type) and dataclasses.is_dataclass(annotation)


def _optional_inner(annotation: Any) -> Any:
    """Return ``T`` for ``T | None`` / ``Optional[T]``, ``None`` if not optional.

    Raises:
        TypeError: for any other union.
    """
    origin = get_origin(annotation)
    if origin is not Union and origin is not types.UnionType:
        return None
    members = get_args(annotation)
    rest = [m for m in members if m is not _NONE_TYPE]
    if len(members) != 2 or len(rest) != 1:
        raise TypeError(
            f"unsupported union {annotation!r}: only 'T | None' is supported"
        )
    return rest[0]


def _literal_values(annotation: Any) -> tuple[Any, ...]:
    values = get_args(annotation)
    for value in values:
        if type(value) not in (str, int, bool):
            raise TypeError(
                f"unsupported Literal value {value!r}: only str, int and bool"
            )
    return values


def _fields(annotation: Any) -> tuple[dict[str, Any], list[str]]:
    """Return ``(field types, required field names)`` of a TypedDict/dataclass."""
    hints = get_type_hints(annotation)
    if typing.is_typeddict(annotation):
        required = [n for n in hints if n in annotation.__required_keys__]
        return dict(hints), required
    fields = [f for f in dataclasses.fields(annotation) if f.init]
    required = [
        f.name
        for f in fields
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    ]
    return {f.name: hints[f.name] for f in fields}, required


def schema_for(annotation: Any) -> dict[str, Any]:
    """Build the JSON Schema of a supported type hint.

    Args:
        annotation: A resolved type hint.

    Returns:
        The JSON Schema as a plain dict.

    Raises:
        TypeError: If the hint is not supported (``Any``, other unions,
            ``dict`` with non-``str`` keys, unsupported containers, ...).
    """
    if annotation in _SCALARS:
        return {"type": _SCALARS[annotation]}
    if annotation is list:
        return {"type": "array"}
    if annotation is dict:
        return {"type": "object"}
    inner = _optional_inner(annotation)
    if inner is not None:
        return {"anyOf": [schema_for(inner), {"type": "null"}]}
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is list:
        return (
            {"type": "array", "items": schema_for(args[0])}
            if args
            else {"type": "array"}
        )
    if origin is dict:
        if not args:
            return {"type": "object"}
        if args[0] is not str:
            raise TypeError(f"dict keys must be str, got {args[0]!r}")
        return {"type": "object", "additionalProperties": schema_for(args[1])}
    if origin is Literal:
        return {"enum": list(_literal_values(annotation))}
    if typing.is_typeddict(annotation) or _is_dataclass_type(annotation):
        types_, required = _fields(annotation)
        return {
            "type": "object",
            "properties": {n: schema_for(t) for n, t in types_.items()},
            "required": required,
            "additionalProperties": False,
        }
    raise TypeError(f"unsupported type {annotation!r}")


def _expected(annotation: Any) -> str:
    """Short human description of what a hint accepts, for error messages."""
    if annotation in _SCALARS:
        if annotation is _NONE_TYPE:
            return "null"
        name = _SCALARS[annotation]
        return f"{'an' if name[0] in 'aeiou' else 'a'} {name}"
    if _optional_inner(annotation) is not None:
        return f"{_expected(_optional_inner(annotation))} or null"
    origin = get_origin(annotation)
    if annotation is list or origin is list:
        return "an array"
    if annotation is dict or origin is dict:
        return "an object"
    if origin is Literal:
        return f"one of {list(get_args(annotation))!r}"
    return "an object"


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _validate(value: Any, annotation: Any, path: str) -> None:
    """Raise :class:`_Invalid` if *value* does not match *annotation*."""
    inner = _optional_inner(annotation)
    if inner is not None:
        if value is not None:
            _validate(value, inner, path)
        return
    if annotation is _NONE_TYPE:
        _require(value is None, value, annotation, path)
    elif annotation is bool:
        _require(isinstance(value, bool), value, annotation, path)
    elif annotation is int:
        _require(_is_number(value, int), value, annotation, path)
    elif annotation is float:
        _require(_is_number(value, (int, float)), value, annotation, path)
        _require_finite(value, path)
    elif annotation is str:
        _require(isinstance(value, str), value, annotation, path)
    elif annotation is list or get_origin(annotation) is list:
        _validate_list(value, annotation, path)
    elif annotation is dict or get_origin(annotation) is dict:
        _validate_dict(value, annotation, path)
    elif get_origin(annotation) is Literal:
        ok = any(type(value) is type(v) and value == v for v in get_args(annotation))
        _require(ok, value, annotation, path)
    else:
        _validate_object(value, annotation, path)


def _is_number(value: Any, kinds: type | tuple[type, ...]) -> bool:
    """Tell whether *value* is one of *kinds*, subclasses included, but no bool.

    Subclasses count, so a ``numpy.float64`` passes as ``float`` and an
    ``IntEnum`` member as ``int``.
    """
    return isinstance(value, kinds) and not isinstance(value, bool)


def _require(ok: bool, value: Any, annotation: Any, path: str) -> None:
    if not ok:
        raise _Invalid(
            path, f"expected {_expected(annotation)}, got {type(value).__name__}"
        )


def _require_finite(value: Any, path: str) -> None:
    """Refuse NaN and the infinities, which JSON has not."""
    # Only a float: math.isfinite raises OverflowError for a huge int.
    if isinstance(value, float) and not math.isfinite(value):
        raise _Invalid(path, f"{value} is not a finite number")


def _validate_list(value: Any, annotation: Any, path: str) -> None:
    _require(isinstance(value, list), value, annotation, path)
    args = get_args(annotation)
    for index, item in enumerate(value):
        if args:
            _validate(item, args[0], f"{path}[{index}]")
        else:
            _validate_any(item, f"{path}[{index}]")


def _validate_dict(value: Any, annotation: Any, path: str) -> None:
    _require(isinstance(value, dict), value, annotation, path)
    args = get_args(annotation)
    for key, item in value.items():
        if not isinstance(key, str):
            raise _Invalid(path, f"object keys must be strings, got {key!r}")
        if args:
            _validate(item, args[1], _join(path, key))
        else:
            _validate_any(item, _join(path, key))


def _validate_any(value: Any, path: str) -> None:
    """Accept any JSON value (what a bare ``list`` / ``dict`` stands for)."""
    if value is None or type(value) in (bool, int, float, str):
        _require_finite(value, path)
        return
    if isinstance(value, list):
        _validate_list(value, list, path)
    elif isinstance(value, dict):
        _validate_dict(value, dict, path)
    else:
        raise _Invalid(path, f"not a JSON value, got {type(value).__name__}")


def _validate_object(value: Any, annotation: Any, path: str) -> None:
    _require(isinstance(value, dict), value, annotation, path)
    types_, required = _fields(annotation)
    for key in value:
        if key not in types_:
            raise _Invalid(_join(path, str(key)), "unknown field")
    for key in required:
        if key not in value:
            raise _Invalid(_join(path, key), "missing required field")
    for key, item in value.items():
        _validate(item, types_[key], _join(path, key))


def mismatch(value: Any, annotation: Any, path: str) -> str | None:
    """Say how a JSON value does not match a type hint, None if it does.

    Args:
        value: The decoded JSON value.
        annotation: A resolved, supported type hint.
        path: Name of the value in the message (``zone``, ``point.x``).
    """
    try:
        _validate(value, annotation, path)
    except _Invalid as exc:
        return str(exc)
    return None


def check_json(value: Any, annotation: Any, path: str) -> None:
    """Check a JSON value against a type hint.

    Args:
        value: The decoded JSON value.
        annotation: A resolved, supported type hint.
        path: Name of the value in messages (``zone``, ``point.x``).

    Raises:
        CapabilityError: With code 400, naming the offending path.
    """
    try:
        _validate(value, annotation, path)
    except _Invalid as exc:
        raise CapabilityError(f"Invalid argument '{exc.path}': {exc.detail}", 400)


def from_json(value: Any, annotation: Any) -> Any:
    """Build Python values from a JSON value already checked by ``check_json``.

    Dataclasses are constructed from their dicts, recursively; ``TypedDict``
    values stay plain dicts.

    Args:
        value: The decoded JSON value.
        annotation: The type hint it was checked against.

    Returns:
        The value, with dataclasses built.
    """
    inner = _optional_inner(annotation)
    if inner is not None:
        return None if value is None else from_json(value, inner)
    origin = get_origin(annotation)
    args = get_args(annotation)
    if annotation is float:
        return float(value)
    if origin is list and args:
        return [from_json(item, args[0]) for item in value]
    if origin is dict and args:
        return {key: from_json(item, args[1]) for key, item in value.items()}
    if typing.is_typeddict(annotation):
        types_, _ = _fields(annotation)
        return {key: from_json(item, types_[key]) for key, item in value.items()}
    if _is_dataclass_type(annotation):
        types_, _ = _fields(annotation)
        built = {key: from_json(item, types_[key]) for key, item in value.items()}
        return annotation(**built)
    return value


def _plain(value: Any) -> Any:
    """Replace dataclass instances with dicts, anywhere in a result.

    Subclasses of ``int`` and ``float`` (``IntEnum``, ``numpy.float64``) become
    the built-in type, so the result pickles and encodes as plain JSON.
    """
    if not isinstance(value, bool):
        if isinstance(value, int) and type(value) is not int:
            return int(value)
        if isinstance(value, float) and type(value) is not float:
            return float(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        # Only the fields the schema advertises (init=False ones are left out).
        return {
            f.name: _plain(getattr(value, f.name))
            for f in dataclasses.fields(value)
            if f.init
        }
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def to_json(value: Any, annotation: Any) -> Any:
    """Turn a capability's return value into JSON-ready data.

    Dataclasses become dicts (like :func:`dataclasses.asdict`), then the result
    is checked against the declared return type.

    Args:
        value: What the method returned.
        annotation: The method's return type hint.

    Returns:
        The JSON-serializable value.

    Raises:
        CapabilityError: With code 500 if the value does not conform to the
            declared type or is not JSON-serializable; the message names the
            Python type found.
    """
    plain = _plain(value)
    try:
        _validate(plain, annotation, "result")
    except _Invalid as exc:
        raise CapabilityError(
            f"The capability returned a value that does not match its declared "
            f"return type at '{exc.path}': {exc.detail}",
            500,
        )
    return plain
