"""Find what an agent class gets wrong in the way it uses its template.

Only the use of the template is judged, on the code already loaded and without
running it. In doubt nothing is reported: a call to the template counts wherever
it is, even under a condition.
"""

from collections.abc import Iterator
from dataclasses import dataclass
import inspect
from pathlib import Path
from types import FunctionType

from PyOrchestrate.core.agent.class_parts import (
    file_of,
    function_of,
    members,
    names_in,
    parts,
    written,
)
from PyOrchestrate.core.agent.raised_errors import raised_errors
from PyOrchestrate.core.agent.template_info import (
    Template,
    framework_method,
    is_framework,
    template_of,
    user_classes,
)
from PyOrchestrate.core.capabilities.declaration import collect_capabilities


@dataclass(frozen=True)
class Check:
    """Something to correct, or to make better, in an agent class."""

    level: str
    """``mistake``: to correct, or the agent fails, does not do its work or leaves out
    that of the template; ``warning``: it works, but loses something or relies on what
    may change; ``tip``: advice."""
    code: str
    title: str
    text: str
    file: str | None = None
    line: int | None = None
    method: str | None = None
    """The method of the life cycle that it is about, if it is about one."""


_LEVELS = ("mistake", "warning", "tip")


def _place(value: object) -> tuple[str | None, int | None]:
    found = function_of(value)
    if found is None:
        return None, None
    code = found[1].__code__
    return Path(code.co_filename).name, code.co_firstlineno


def _place_of(cls: type) -> tuple[str | None, int | None]:
    return file_of(cls), vars(cls).get("__firstlineno__")


def _mentions(cls: type, function: FunctionType) -> tuple[set[str], list[object]]:
    """Return what a method names, and the values of those that are global.

    The methods of the agent and the functions of the same module that it names are
    looked into as well: the call to the template may be there.
    """
    names: set[str] = set()
    values: list[object] = []
    owners, todo, seen = written(cls), [function], {id(function)}
    while todo:
        current = todo.pop()
        found = names_in(current)
        names |= found
        for name in found:
            value = current.__globals__.get(name)
            values.append(value)
            method = vars(owners[name])[name] if name in owners else None
            for item in (value, method):
                if (
                    isinstance(item, FunctionType)
                    and item.__module__ == function.__module__
                    and id(item) not in seen
                ):
                    seen.add(id(item))
                    todo.append(item)
    return names, values


def _breaks_chain(cls: type, name: str) -> object | None:
    """Return the first override that never calls the next one, if there is one."""
    for i, base in enumerate(cls.__mro__):
        if name not in vars(base):
            continue
        value = vars(base)[name]
        if is_framework(base) or not isinstance(value, FunctionType):
            return None
        names, values = _mentions(cls, value)
        # With getattr() the name may be made while it runs.
        if name not in names and not {"super", "getattr"} <= names:
            return value
        # `Template.setup(self)` goes to a class of its choice, not to the next one.
        for later in cls.__mro__[i + 1 :]:
            if later.__name__ in names or any(item is later for item in values):
                return None
    return None


def _final_overridden(
    cls: type, template: Template, owners: dict[str, type]
) -> Iterator[Check]:
    work = next((hook.name for hook in template.hooks if hook.required), "pre_runner")
    hints = {"stop": "on_stop()", "validate_config": "a @check method on Config"}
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
            method=name,
        )


def _super_not_called(cls: type, template: Template) -> Iterator[Check]:
    for hook in template.hooks:
        found = framework_method(cls, hook.name)
        # Nothing is lost where the template does nothing.
        if found is None or not found[1].__code__.co_names:
            continue
        if broken := _breaks_chain(cls, hook.name):
            title = f"{hook.name}() does not call super().{hook.name}()"
            text = f"The call is required: the template does its part in {hook.name}()."
            place = _place(broken)
            yield Check(
                "mistake", "super-not-called", title, text, *place, method=hook.name
            )


# The template works without these: see LoopingAgent._min_interval.
_OPTIONAL_SETTINGS = {"min_interval"}


def _config(cls: type, template: Template) -> Iterator[Check]:
    base = next(item for item in cls.__mro__ if is_framework(item))
    wanted, given = parts(base, "Config"), parts(cls, "Config")
    if not given or not wanted or wanted[0] in given:
        return
    # A property and a value given in __init__ count as well.
    have = set().union(
        *(names_in(vars(part).get("__init__")) for part in given),
        *(vars(part) for part in given),
    )
    needed = dict.fromkeys(name for part in wanted for name in members(part))
    missing = [name for name in needed if name not in have | _OPTIONAL_SETTINGS]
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
            used = value is inspect.getattr_static(cls, part, None)
            if not isinstance(value, type) or is_framework(value) or not used:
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


def _errors_not_listed(cls: type, owners: dict[str, type]) -> Iterator[Check]:
    for name, spec in collect_capabilities(cls).items():
        method = vars(owners[name])[name] if name in owners else None
        if not isinstance(method, FunctionType):
            continue
        listed = {error.reason for error in spec.errors}
        raised = [
            item
            for item in raised_errors(cls, method)
            if item.error.reason not in listed
        ]
        if not raised:
            continue
        names = list(dict.fromkeys(item.error.__name__ for item in raised))
        *others, last = names
        told = f"{', '.join(others)} and {last}" if others else last
        yield Check(
            "tip",
            "error-not-listed",
            "Tell the errors to expect",
            f"{name}() raises {told}, which {'are' if others else 'is'} not in its "
            "errors: who calls it cannot know.",
            raised[0].file,
            raised[0].line,
        )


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
        *_errors_not_listed(cls, owners),
    ]
    return tuple(sorted(checks, key=lambda check: _LEVELS.index(check.level)))
