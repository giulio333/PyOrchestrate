"""Read the parts of an agent class without running anything of it."""

import functools
import inspect
from pathlib import Path
import sys
from types import FunctionType

from PyOrchestrate.core.agent.template_info import user_classes
from PyOrchestrate.core.base.base import _is_setting

MISSING = object()
"""Stands for the value of a field that has none."""


def function_of(value: object) -> tuple[str, FunctionType] | None:
    """Return the kind of a class member and its function, if it has one."""
    kind, function = "method", value
    if isinstance(value, staticmethod):
        kind, function = "static", value.__func__
    elif isinstance(value, classmethod):
        kind, function = "class", value.__func__
    elif isinstance(value, property):
        kind, function = "property", value.fget
    elif isinstance(value, functools.cached_property):
        kind, function = "property", value.func
    if not isinstance(function, FunctionType):
        return None
    function = inspect.unwrap(function)
    return (kind, function) if isinstance(function, FunctionType) else None


def written(cls: type) -> dict[str, type]:
    """Return the names the user defined, and the class each one comes from."""
    owners: dict[str, type] = {}
    for base in user_classes(cls):
        for name in vars(base):
            if not (name.startswith("__") and name.endswith("__")):
                owners.setdefault(name, base)
    return owners


def members(cls: type) -> dict[str, object]:
    """Return the public fields a class declares, `MISSING` for one with no value."""
    fields = dict.fromkeys(inspect.get_annotations(cls), MISSING) | dict(vars(cls))
    return {
        name: value
        for name, value in fields.items()
        if not name.startswith("_") and (value is MISSING or _is_setting(value))
    }


def parts(cls: type, name: str) -> tuple[type, ...]:
    """Return the classes `Config` or `Plugin` is made of, the last one first."""
    part = inspect.getattr_static(cls, name, None)
    return part.__mro__[:-1] if isinstance(part, type) else ()


def file_of(cls: type) -> str | None:
    """Return the name of the file a class is in, without its folder."""
    functions = [found[1] for v in vars(cls).values() if (found := function_of(v))]
    # Its own first: a class may also hold a function of another module.
    functions.sort(key=lambda function: function.__module__ != cls.__module__)
    path = functions[0].__code__.co_filename if functions else None
    if path is None and cls.__module__.partition(".")[0] not in sys.stdlib_module_names:
        path = getattr(sys.modules.get(cls.__module__), "__file__", None)
    return Path(path).name if path else None
