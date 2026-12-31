"""Describe an agent class for a person who has not read its code.

The class is read, never run: no agent, ``Config`` or ``Plugin`` is built and no
property is evaluated. A value written in the code may be a secret, so none is
returned: a parameter with a default shows ``...``. Docstrings, names and
annotations are returned as they are.
"""

from dataclasses import dataclass
from enum import Enum
import inspect
import json
from pathlib import Path
import re
import sys
from types import FunctionType, UnionType
from typing import (
    Annotated,
    Any,
    ForwardRef,
    Literal,
    Union,
    get_args,
    get_origin,
)

from PyOrchestrate.core.agent.checks import Check, check_agent_class
from PyOrchestrate.core.agent.class_parts import (
    MISSING,
    file_of,
    function_of,
    members,
    names_in,
    parts,
    written,
)
from PyOrchestrate.core.agent.template_info import (
    Template,
    is_framework,
    runs_in,
    template_of,
    user_classes,
)
from PyOrchestrate.core.capabilities.declaration import ErrorSpec, collect_capabilities

_LONGEST_DOC = 4000
_CONFIG_LABELS = {
    "PoolAgentConfig": "Pool",
    "PeriodicAgentConfig": "Periodic",
    "LoopingAgentConfig": "Looping",
    "ConsumerAgentConfig": "Consumer",
}


@dataclass(frozen=True)
class Method:
    """A method the user wrote."""

    name: str
    kind: str
    """``method``, ``static``, ``class`` or ``property``."""
    signature: str | None
    """The parameters, without ``self`` or ``cls``; None for a property."""
    returns: str | None
    doc: str | None
    internal: bool
    """Whether the name starts with an underscore."""
    defined_in: str | None
    """The class that defines it, when it is not the one described."""
    file: str
    line: int


@dataclass(frozen=True)
class LifeCycleStep:
    """A method of the template, in the order they run."""

    name: str
    summary: str
    status: str
    """``written`` by the user, left to the ``template``, or ``forbidden``: a method
    the template runs the agent with, overridden all the same."""
    required: bool
    repeats: bool
    method: Method | None
    """What the user wrote; None when it is left to the template."""


@dataclass(frozen=True)
class DescribedCapability:
    """A method declared with ``@capability``."""

    method: Method
    description: str
    side_effects: bool
    timeout: float
    input_schema: dict[str, Any]
    """JSON Schema of the arguments, without their defaults."""
    output_schema: dict[str, Any]
    """JSON Schema of the result."""
    errors: tuple[ErrorSpec, ...]
    """The expected errors it declares."""


@dataclass(frozen=True)
class Setting:
    """A field of the ``Config`` of an agent."""

    name: str
    type: str | None
    default: str | None
    """As JSON text, only for a plain value that the template gives."""
    set_in_code: bool
    """Whether the default is one the user wrote, which is not returned."""
    origin: str
    """``own``; ``template``; or ``changed``, for a field of the template to which the
    user gives another default."""
    declared_by: str
    """``Base``, ``Consumer``, ``Looping``, ``Periodic``, ``Pool``, or the user's Config
    class."""


@dataclass(frozen=True)
class NamedType:
    """An attribute or a plugin: its value is not returned."""

    name: str
    type: str | None


@dataclass(frozen=True)
class ClassDescription:
    """How an agent class is made."""

    name: str
    module: str
    file: str | None
    """The name of the file, without its folder."""
    line: int | None
    """None before Python 3.13, where it would take reading the file."""
    doc: str | None
    template: str
    runs_in: str
    bases: tuple[str, ...]
    """The other classes of the user it is made of."""
    life_cycle: tuple[LifeCycleStep, ...]
    managed: tuple[str, ...]
    """The methods the template runs the agent with."""
    capabilities: tuple[DescribedCapability, ...]
    methods: tuple[Method, ...]
    settings: tuple[Setting, ...]
    attributes: tuple[NamedType, ...]
    """The ones annotated in the class; not those made inside a method."""
    plugins: tuple[NamedType, ...]
    checks: tuple[Check, ...]
    """What to correct, the worst first."""


class _Text:
    """Stands for an annotation or a default in a signature."""

    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:
        return self.text


def _doc(value: object) -> str | None:
    text = inspect.cleandoc(value).strip() if isinstance(value, str) else ""
    if len(text) > _LONGEST_DOC:
        return f"{text[:_LONGEST_DOC]}…"
    return text or None


def _name(value: object, name: str) -> str:
    module = getattr(value, "__module__", None)
    if module in (None, "builtins"):
        return name
    # What Python 3.13 defines in `pathlib._local` is imported from `pathlib`.
    public = module.partition("._")[0]
    if vars(sys.modules.get(public, sys)).get(name) is value:
        module = public
    return f"{module}.{name}"


def _literal(value: object) -> str:
    if isinstance(value, Enum):
        return f"{_name(type(value), type(value).__qualname__)}.{value.name}"
    if type(value) in (str, bytes, int, bool, type(None)):
        return repr(value)
    return f"{type(value).__name__}(...)"


def _written_type(annotation: Any) -> str:
    """Write an annotation without printing the objects it may hold."""
    if isinstance(annotation, str):
        return annotation
    if isinstance(annotation, ForwardRef):
        return annotation.__forward_arg__
    if annotation is None or annotation is type(None):
        return "None"
    if annotation is Ellipsis:
        return "..."
    if isinstance(annotation, list):  # The parameters of a Callable.
        return f"[{', '.join(map(_written_type, annotation))}]"
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return _written_type(arguments[0])
    if origin is Literal:
        return f"Literal[{', '.join(map(_literal, arguments))}]"
    if origin in (Union, UnionType):
        return " | ".join(map(_written_type, arguments))
    if origin is not None:
        name = _written_type(origin)
        if not arguments:
            return name
        return f"{name}[{', '.join(map(_written_type, arguments))}]"
    if isinstance(annotation, type):
        return _name(annotation, annotation.__qualname__)
    # A type variable, a NewType, an alias or a name like `typing.Self`.
    if type(annotation).__module__ in ("typing", "typing_extensions"):
        return _name(annotation, getattr(annotation, "__name__", "..."))
    return f"{type(annotation).__name__}(...)"


def annotation_text(annotation: object, module: str) -> str:
    """Render an annotation as its author wrote it, or close to that.

    The metadata of an ``Annotated`` is left out, and no object in it is printed: it
    may hold a value.

    Args:
        annotation: The annotation; a string is returned as it is.
        module: The module it is in, left out of the names as those of the
            framework are.
    """
    if isinstance(annotation, str):
        return annotation
    left_out = rf"typing|collections\.abc|PyOrchestrate(?:\.\w+)*|{re.escape(module)}"
    text = _written_type(annotation)
    return re.sub(rf"(?<![\w.'\"])(?:{left_out})\.(?=\w)", "", text)


def _signature(function: FunctionType, kind: str) -> tuple[str | None, str | None]:
    """Return the parameters and the return type, without any default."""
    signature = inspect.signature(function)
    empty, module = inspect.Parameter.empty, function.__module__
    returns = (
        None
        if signature.return_annotation is inspect.Signature.empty
        else annotation_text(signature.return_annotation, module)
    )
    if kind == "property":
        return None, returns
    parameters = [
        parameter.replace(
            default=empty if parameter.default is empty else _Text("..."),
            annotation=(
                empty
                if parameter.annotation is empty
                else _Text(annotation_text(parameter.annotation, module))
            ),
        )
        for parameter in signature.parameters.values()
    ]
    if kind != "static":
        parameters = parameters[1:]
    return str(inspect.Signature(parameters)), returns


def _method(cls: type, owner: type, name: str) -> Method | None:
    found = function_of(vars(owner)[name])
    if found is None:
        return None
    kind, function = found
    signature, returns = _signature(function, kind)
    return Method(
        name,
        kind,
        signature,
        returns,
        _doc(function.__doc__),
        name.startswith("_"),
        None if owner is cls else owner.__name__,
        Path(function.__code__.co_filename).name,
        function.__code__.co_firstlineno,
    )


def _life_cycle(
    cls: type, template: Template, owners: dict[str, type]
) -> tuple[LifeCycleStep, ...]:
    steps = [
        LifeCycleStep(
            hook.name,
            hook.summary,
            "written" if hook.name in owners else "template",
            hook.required,
            hook.repeats,
            _method(cls, owners[hook.name], hook.name) if hook.name in owners else None,
        )
        for hook in template.hooks
    ]
    # Next to the method whose work it takes.
    place = next(i for i, step in enumerate(steps) if step.name != "setup")
    steps[place:place] = [
        LifeCycleStep(
            name,
            f"Belongs to the {template.label} template: it must not be overridden.",
            "forbidden",
            False,
            False,
            _method(cls, owners[name], name),
        )
        for name in template.managed
        if name in owners
    ]
    return tuple(steps)


def _setting(name: str, classes: list[type], given: bool) -> Setting:
    """Describe a field.

    Args:
        name: The field.
        classes: The ones that declare it, the last one first.
        given: Whether the user's code gives it a value, in any way.
    """
    first = next((c for c in reversed(classes) if is_framework(c)), None)
    changed = given or not is_framework(classes[0])
    owner = first or classes[-1]
    kind, default, in_code = None, None, False
    for cls in classes:
        annotation = inspect.get_annotations(cls).get(name, MISSING)
        if annotation is not MISSING:
            kind = annotation_text(annotation, cls.__module__)
            break
    for cls in classes:
        value = vars(cls).get(name, MISSING)
        if value is not MISSING:
            in_code = given or not is_framework(cls)
            if not in_code and isinstance(value, (bool, int, float, str, type(None))):
                default = json.dumps(value)
            break
    return Setting(
        name,
        kind,
        default,
        in_code,
        "own" if first is None else "changed" if changed else "template",
        _CONFIG_LABELS.get(owner.__name__, "Base") if first else owner.__name__,
    )


def _settings(cls: type) -> tuple[Setting, ...]:
    declared: dict[str, list[type]] = {}
    # By a property or in __init__ as well: the template's default would be wrong.
    given: set[str] = set()
    for part in parts(cls, "Config"):
        for name in members(part):
            declared.setdefault(name, []).append(part)
        if not is_framework(part):
            given |= {
                name
                for name, value in vars(part).items()
                if not isinstance(value, type)
            }
            given |= names_in(vars(part).get("__init__"))
    settings = [
        _setting(name, classes, name in given) for name, classes in declared.items()
    ]
    # The user's own first, then the template's from the closest one.
    order = ["Pool", "Periodic", "Looping", "Consumer", "Base"]
    settings.sort(
        key=lambda item: -1 if item.origin == "own" else order.index(item.declared_by)
    )
    return tuple(settings)


def _attributes(cls: type) -> tuple[NamedType, ...]:
    found: dict[str, NamedType] = {}
    for base in user_classes(cls):
        for name, annotation in inspect.get_annotations(base).items():
            if name not in ("config", "plugin"):
                text = annotation_text(annotation, base.__module__)
                found.setdefault(name, NamedType(name, text))
    return tuple(found.values())


def _plugins(cls: type) -> tuple[NamedType, ...]:
    # The rule of PluginManager: anything that is not None is a plugin.
    found: dict[str, object] = {}
    for part in reversed(parts(cls, "Plugin")):
        found.update(members(part))
    return tuple(
        NamedType(name, type(value).__name__)
        for name, value in found.items()
        if value is not None and value is not MISSING
    )


def describe_agent_class(cls: type) -> ClassDescription:
    """Tell how an agent class is made and how it uses its template.

    Args:
        cls: A concrete agent class.

    Raises:
        TypeError: If the class is not an agent, or declares an invalid
            capability.
    """
    template = template_of(cls)
    owners = written(cls)
    capabilities = []
    for name, spec in collect_capabilities(cls).items():
        method = _method(cls, owners[name], name) if name in owners else None
        if method is not None:
            capabilities.append(
                DescribedCapability(
                    method,
                    spec.description,
                    spec.side_effects,
                    spec.timeout,
                    spec.input_schema,
                    spec.output_schema,
                    spec.errors,
                )
            )
    told = {hook.name for hook in template.hooks} | set(template.managed)
    told.update(item.method.name for item in capabilities)
    methods = (
        _method(cls, owner, name) for name, owner in owners.items() if name not in told
    )
    return ClassDescription(
        name=cls.__name__,
        module=cls.__module__,
        file=file_of(cls),
        line=vars(cls).get("__firstlineno__"),
        doc=_doc(vars(cls).get("__doc__")),
        template=template.label,
        runs_in=runs_in(cls),
        bases=tuple(base.__name__ for base in user_classes(cls)[1:]),
        life_cycle=_life_cycle(cls, template, owners),
        managed=template.managed,
        capabilities=tuple(capabilities),
        methods=tuple(method for method in methods if method is not None),
        settings=_settings(cls),
        attributes=_attributes(cls),
        plugins=_plugins(cls),
        checks=check_agent_class(cls),
    )
