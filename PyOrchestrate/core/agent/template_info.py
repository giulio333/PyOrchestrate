"""What each agent template offers: the methods it calls and the ones it keeps.

The sentences are written for a person looking at an agent class; the docstrings
of the templates are for whoever writes one.
"""

from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.process import BaseProcess
import os
from pathlib import Path
import sys
from types import FunctionType
from typing import Generic, Protocol

_FRAMEWORK = "PyOrchestrate"
_STANDARD_LIBRARY = Path(os.__file__).parent


@dataclass(frozen=True)
class Hook:
    """A method a template calls and an agent may write."""

    name: str
    summary: str
    required: bool = False
    repeats: bool = False


@dataclass(frozen=True)
class Template:
    """The methods of a template, in the order they run."""

    key: str
    """``base``, ``looping``, ``periodic`` or ``pool``."""
    label: str
    hooks: tuple[Hook, ...]
    managed: tuple[str, ...]
    """The ``@final`` methods, which run the agent and are not to be overridden."""


_PREPARE = "Override it to prepare what the agent needs, calling super().setup() first."
_RELEASE = "Override it to release what setup() opened"
_WAITS = Hook("setup", f"Waits for the orchestrator's go. {_PREPARE}")
_ON_CLOSE = Hook("on_close", f"Called last, in the agent itself. {_RELEASE}.")
_ON_STOP = {
    "thread": Hook(
        "on_stop", "Called when the agent is asked to stop, by whoever stops it."
    ),
    "process": Hook(
        "on_stop",
        "Called when the agent is asked to stop. When the orchestrator stops it, "
        "this runs in the orchestrator's process, on a copy of the agent: release "
        "resources in on_close().",
    ),
}
_WORK = {
    "base": (
        _WAITS,
        Hook("execute", "The work of the agent, done once.", required=True),
    ),
    "looping": (
        _WAITS,
        Hook(
            "cycle",
            "The work of the agent, repeated until it stops or reaches limit.",
            required=True,
            repeats=True,
        ),
    ),
    "periodic": (
        Hook("setup", f"Creates the timer. {_PREPARE}"),
        Hook(
            "runner",
            "The work of the agent, repeated every execution_interval.",
            required=True,
            repeats=True,
        ),
    ),
    "pool": (
        Hook("setup", f"Starts the inner orchestrator and its workloads. {_PREPARE}"),
        Hook(
            "pre_runner",
            "Called at every interval, before looking at the pool.",
            repeats=True,
        ),
        Hook(
            "post_runner",
            "Called at every interval while the pool is at work.",
            repeats=True,
        ),
    ),
}
_CLOSES = {
    "pool": Hook(
        "on_close",
        f"Stops the inner orchestrator. {_RELEASE}, calling super().on_close().",
    )
}
_MANAGED = ("run", "stop", "execute", "safe_cycle", "cycle", "runner")
_MANAGED_COUNT = {"base": 2, "looping": 4, "periodic": 5, "pool": 6}
# By name: importing the pool agent here would import the orchestrator, which
# imports the agents.
_TEMPLATES = {
    "BaseAgent": "base",
    "LoopingAgent": "looping",
    "PeriodicAgent": "periodic",
    "PoolAgent": "pool",
}


def is_framework(cls: type) -> bool:
    """Tell whether a class is one of PyOrchestrate."""
    return cls.__module__ == _FRAMEWORK or cls.__module__.startswith(f"{_FRAMEWORK}.")


def runs_in(cls: type) -> str:
    """Return ``process`` or ``thread``."""
    return "process" if issubclass(cls, BaseProcess) else "thread"


def template_of(cls: type) -> Template:
    """Return the template an agent class follows.

    Raises:
        TypeError: If the class is not an agent.
    """
    for base in cls.__mro__:
        if is_framework(base) and base.__name__ in _TEMPLATES:
            key = _TEMPLATES[base.__name__]
            hooks = (
                *_WORK[key],
                _ON_STOP[runs_in(cls)],
                _CLOSES.get(key, _ON_CLOSE),
            )
            return Template(
                key, key.capitalize(), hooks, _MANAGED[: _MANAGED_COUNT[key]]
            )
    raise TypeError(f"{cls.__name__} is not an agent class")


def is_standard_module(name: str) -> bool:
    """Tell whether a module is of the standard library, and not one named like it."""
    path = getattr(sys.modules.get(name), "__file__", None)
    return name.partition(".")[0] in sys.stdlib_module_names and (
        path is None or Path(path).is_relative_to(_STANDARD_LIBRARY)
    )


def _is_standard(cls: type) -> bool:
    # Looked up as well: `type()` puts a class with an abstract base in `abc`.
    module = sys.modules.get(cls.__module__)
    return (
        is_standard_module(cls.__module__)
        and getattr(module, cls.__name__, None) is cls
    )


def user_classes(cls: type) -> tuple[type, ...]:
    """Return the classes the user wrote among those ``cls`` is made of, itself first.

    Neither the ones of the framework nor those of the standard library count.
    """
    known: set[type] = {object}
    for base in cls.__mro__:
        if is_framework(base):
            known.update(base.__mro__)
    return tuple(
        base
        for base in cls.__mro__
        if base not in known
        and base not in (Generic, Protocol)
        and not _is_standard(base)
    )


def framework_method(cls: type, name: str) -> tuple[type, Callable] | None:
    """Return the method of the framework a class inherits, and where it is.

    Args:
        cls: The agent class.
        name: The method, whether or not the user overrides it.
    """
    for base in cls.__mro__:
        if is_framework(base) and isinstance(vars(base).get(name), FunctionType):
            return base, vars(base)[name]
    return None
