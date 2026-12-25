"""Read the parts of an agent class without running anything of it."""

from collections.abc import Iterator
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


def functions_under(function: object) -> Iterator[FunctionType]:
    """Yield a function and the ones that its decorators hide, each of them once.

    Args:
        function: The function; anything else yields nothing.
    """
    seen: set[int] = set()
    waiting = [function]
    while waiting:
        item = waiting.pop()
        if not isinstance(item, FunctionType) or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        waiting.append(getattr(item, "__wrapped__", None))
        for cell in item.__closure__ or ():
            try:
                waiting.append(cell.cell_contents)
            except ValueError:  # Not assigned yet.
                pass


def codes_in(code: CodeType) -> Iterator[CodeType]:
    """Yield a piece of code and the ones of its inner functions."""
    yield code
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            yield from codes_in(constant)


def names_in(function: object) -> set[str]:
    """Return every name a function mentions, looking under its decorators.

    Args:
        function: The function; anything else mentions nothing.
    """
    found: set[str] = set()
    for item in functions_under(function):
        for code in codes_in(item.__code__):
            found.update(code.co_names)
            for constant in code.co_consts:
                if isinstance(constant, str):
                    found.add(constant)
                elif isinstance(constant, tuple):  # The keywords of a call.
                    found.update(name for name in constant if isinstance(name, str))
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
