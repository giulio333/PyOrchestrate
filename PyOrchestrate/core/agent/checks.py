"""Find what an agent class gets wrong in the way it uses its template.

Only the use of the template is judged, on the code already loaded and without
running it. In doubt nothing is reported: a call to the template counts wherever
it is, even under a condition.
"""

from collections.abc import Iterator
from dataclasses import dataclass
import inspect
from pathlib import Path
from types import CodeType, FunctionType

from PyOrchestrate.core.agent.class_parts import (
    MISSING,
    file_of,
    function_of,
    members,
    parts,
    written,
)
from PyOrchestrate.core.agent.template_info import (
    Template,
    is_framework,
    template_of,
    user_classes,
)
from PyOrchestrate.core.capabilities.declaration import collect_capabilities


@dataclass(frozen=True)
class Check:
    """Something to correct, or to make better, in an agent class."""

    level: str
    """``mistake``: the agent fails or does not do its work; ``warning``: it works,
    but loses something or relies on what may change; ``tip``: advice."""
    code: str
    title: str
    text: str
    file: str | None = None
    line: int | None = None


_WAITS = "The template waits there for the orchestrator's go. Call it first."
NEEDS_SUPER = {
    ("base", "setup"): ("warning", _WAITS),
    ("base", "execute"): ("warning", _WAITS),
    ("looping", "setup"): ("warning", _WAITS),
    ("periodic", "setup"): (
        "mistake",
        "The template creates its timer there, and the agent fails without it. "
        "Call it first.",
    ),
    ("pool", "setup"): (
        "mistake",
        "The template starts the inner orchestrator there, and the agent fails "
        "without it. Call it first.",
    ),
    ("pool", "on_close"): (
        "warning",
        "The template stops the inner orchestrator there: without it the agents of "
        "the pool are left behind.",
    ),
}
"""The methods of a template that do something, and what is lost without them."""
_LEVELS = ("mistake", "warning", "tip")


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


def _place(value: object) -> tuple[str | None, int | None]:
    found = function_of(value)
    if found is None:
        return None, None
    code = found[1].__code__
    return Path(code.co_filename).name, code.co_firstlineno


def _place_of(cls: type) -> tuple[str | None, int | None]:
    return file_of(cls), vars(cls).get("__firstlineno__")


def _breaks_chain(cls: type, name: str) -> object | None:
    """Return the first override that does not call the next one, if any does not."""
    for base in cls.__mro__:
        if name not in vars(base):
            continue
        value = vars(base)[name]
        if is_framework(base) or not isinstance(value, FunctionType):
            return None
        if name not in names_in(value):
            return value
    return None


def _final_overridden(
    cls: type, template: Template, owners: dict[str, type]
) -> Iterator[Check]:
    work = next((hook.name for hook in template.hooks if hook.required), "pre_runner")
    hints = {"stop": "on_stop()", "validate_config": "Config.validate()"}
    for name in (*template.managed, "validate_config"):
        value = vars(owners[name])[name] if name in owners else None
        if not isinstance(value, FunctionType):
            continue
        broken = _breaks_chain(cls, name)
        move = f"Move this code to {hints.get(name, f'{work}()')}."
        text = (
            f"It belongs to the {template.label} template, and this version never "
            f"calls super().{name}(). {move}"
            if broken
            else f"It works because it calls super().{name}(), but the template may "
            f"change it. {move}"
        )
        yield Check(
            "mistake" if broken else "warning",
            "final-overridden",
            f"{name}() must not be overridden",
            text,
            *_place(broken or value),
        )


def _super_not_called(cls: type, template: Template) -> Iterator[Check]:
    for (key, name), (level, text) in NEEDS_SUPER.items():
        if key == template.key and (broken := _breaks_chain(cls, name)):
            title = f"{name}() does not call super().{name}()"
            yield Check(level, "super-not-called", title, text, *_place(broken))


def _config(cls: type, template: Template) -> Iterator[Check]:
    base = next(item for item in cls.__mro__ if is_framework(item))
    wanted, given = parts(base, "Config"), parts(cls, "Config")
    if not given or not wanted or wanted[0] in given:
        return
    # A value given in __init__ counts as well.
    have = set().union(
        *(names_in(vars(part).get("__init__")) for part in given),
        *({k for k, v in members(part).items() if v is not MISSING} for part in given),
    )
    needed = dict.fromkeys(name for part in wanted for name in members(part))
    missing = [name for name in needed if name not in have]
    place = _place_of(cls)
    extend = f"Make it extend {base.__name__}.Config."
    if missing:
        title = f"Config lacks settings of the {template.label} template"
        text = f"Missing: {', '.join(missing)}. {extend}"
        yield Check("mistake", "config-settings-missing", title, text, *place)
    elif template.key != "base":  # Its Config adds nothing of its own.
        title = "Config does not extend the one of the template"
        text = f"It has every setting, but not their validation. {extend}"
        yield Check("warning", "config-not-extended", title, text, *place)


def _docstrings(
    cls: type, template: Template, owners: dict[str, type]
) -> Iterator[Check]:
    required = {hook.name for hook in template.hooks if hook.required}
    others = {hook.name for hook in template.hooks} | set(template.managed)
    others |= {"validate_config", *collect_capabilities(cls)}
    bare = [
        (name, vars(owner)[name])
        for name, owner in owners.items()
        if (name in required or not (name in others or name.startswith("_")))
        and (found := function_of(vars(owner)[name]))
        and not found[1].__doc__
    ]
    bare.sort(key=lambda item: item[0] not in required)
    names = [f"{name}()" for name, _ in bare]
    if not vars(cls).get("__doc__"):
        names.insert(0, cls.__name__)
    if names:
        place = _place(bare[0][1]) if bare else _place_of(cls)
        text = f"Add a docstring to: {', '.join(names)}."
        yield Check("tip", "docstrings-missing", "Say what it does", text, *place)


def _annotations(cls: type) -> Iterator[Check]:
    for part, field in (("Config", "config"), ("Plugin", "plugin")):
        for base in user_classes(cls):
            value = vars(base).get(part)
            if not isinstance(value, type) or is_framework(value):
                continue
            if field not in inspect.get_annotations(base):
                yield Check(
                    "tip",
                    "annotation-missing",
                    f"{part} is not declared",
                    f"Add {field}: {part} to the class, so that a type checker knows "
                    "it.",
                    *_place_of(base),
                )
            break


def check_agent_class(cls: type) -> tuple[Check, ...]:
    """Return what to correct in an agent class, the worst first.

    Args:
        cls: A concrete agent class.

    Raises:
        TypeError: If the class is not an agent.
    """
    template, owners = template_of(cls), written(cls)
    checks = [
        *_final_overridden(cls, template, owners),
        *_super_not_called(cls, template),
        *_config(cls, template),
        *_docstrings(cls, template, owners),
        *_annotations(cls),
    ]
    return tuple(sorted(checks, key=lambda check: _LEVELS.index(check.level)))
