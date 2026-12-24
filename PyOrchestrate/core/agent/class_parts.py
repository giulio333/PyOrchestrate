"""Read the parts of an agent class without running anything of it."""

import functools
import inspect
from pathlib import Path
import sys
from types import CodeType, FunctionType

from PyOrchestrate.core.agent.template_info import is_standard_module, user_classes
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
    """Return the names an agent takes from the user, and the class of each one.

    A name of a mixin that comes after the template, which has it too, is left out:
    Python takes the one of the template.
    """
    owners: dict[str, type] = {}
    for base in cls.__mro__:
        for name in vars(base):
            if not (name.startswith("__") and name.endswith("__")):
                owners.setdefault(name, base)
    users = user_classes(cls)
    return {name: owner for name, owner in owners.items() if owner in users}


def names_in(function: object, _seen: set[int] | None = None) -> set[str]:
    """Return every name a function mentions, looking under its decorators.

    Args:
        function: The function; anything else mentions nothing.
    """
    seen = set() if _seen is None else _seen
    if not isinstance(function, FunctionType) or id(function) in seen:
        return set()
    seen.add(id(function))
    found: set[str] = set()
    codes = [function.__code__]
    while codes:
        code = codes.pop()
        found.update(code.co_names)
        for constant in code.co_consts:
            if isinstance(constant, CodeType):
                codes.append(constant)
            elif isinstance(constant, str):
                found.add(constant)
            elif isinstance(constant, tuple):  # The keywords of a call.
                found.update(item for item in constant if isinstance(item, str))
    under: list[object] = [getattr(function, "__wrapped__", None)]
    for cell in function.__closure__ or ():
        try:
            under.append(cell.cell_contents)
        except ValueError:  # Not assigned yet.
            pass
    for item in under:
        found |= names_in(item, seen)
    return found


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
    if path is None and not is_standard_module(cls.__module__):
        path = getattr(sys.modules.get(cls.__module__), "__file__", None)
    return Path(path).name if path else None
