"""Describe an agent class for a person who has not read its code.

The class is read, never run: no agent, ``Config`` or ``Plugin`` is built and no
property is evaluated. A value written in the code may be a secret, so none is
returned: a parameter with a default shows ``...``. Docstrings, names and
annotations are returned as they are.
"""

from dataclasses import dataclass
import functools
import inspect
from pathlib import Path
import re
import sys
from types import FunctionType

from PyOrchestrate.core.agent.template_info import (
    Template,
    runs_in,
    template_of,
    user_classes,
)
from PyOrchestrate.core.capabilities.declaration import collect_capabilities

_LONGEST_DOC = 4000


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


def annotation_text(annotation: object, module: str) -> str:
    """Render an annotation as its author wrote it, or close to that.

    Args:
        annotation: The annotation; a string is returned as it is.
        module: The module it is in, left out of the names.
    """
    if isinstance(annotation, str):
        return annotation
    text = inspect.formatannotation(annotation)
    return re.sub(rf"(?<![\w.])(?:typing|{re.escape(module)})\.", "", text)


def _function_of(value: object) -> tuple[str, FunctionType] | None:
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
    found = _function_of(vars(owner)[name])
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


def _written(cls: type) -> dict[str, type]:
    """Return the names the user defined, and the class each one comes from."""
    owners: dict[str, type] = {}
    for base in user_classes(cls):
        for name in vars(base):
            if not (name.startswith("__") and name.endswith("__")):
                owners.setdefault(name, base)
    return owners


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


def _file_of(cls: type) -> str | None:
    functions = [found[1] for v in vars(cls).values() if (found := _function_of(v))]
    # Its own first: a class may also hold a function of another module.
    functions.sort(key=lambda function: function.__module__ != cls.__module__)
    path = functions[0].__code__.co_filename if functions else None
    if path is None and cls.__module__.partition(".")[0] not in sys.stdlib_module_names:
        path = getattr(sys.modules.get(cls.__module__), "__file__", None)
    return Path(path).name if path else None


def describe_agent_class(cls: type) -> ClassDescription:
    """Tell how an agent class is made and how it uses its template.

    Args:
        cls: A concrete agent class.

    Raises:
        TypeError: If the class is not an agent, or declares an invalid
            capability.
    """
    template = template_of(cls)
    owners = _written(cls)
    capabilities = []
    for name, spec in collect_capabilities(cls).items():
        method = _method(cls, owners[name], name) if name in owners else None
        if method is not None:
            capabilities.append(
                DescribedCapability(
                    method, spec.description, spec.side_effects, spec.timeout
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
        file=_file_of(cls),
        line=vars(cls).get("__firstlineno__"),
        doc=_doc(vars(cls).get("__doc__")),
        template=template.label,
        runs_in=runs_in(cls),
        bases=tuple(base.__name__ for base in user_classes(cls)[1:]),
        life_cycle=_life_cycle(cls, template, owners),
        managed=template.managed,
        capabilities=tuple(capabilities),
        methods=tuple(method for method in methods if method is not None),
    )
