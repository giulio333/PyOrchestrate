"""Declaring capabilities on agent methods and collecting them from a class."""

from __future__ import annotations

import inspect
import weakref
from dataclasses import asdict, dataclass, field
from collections.abc import Sequence
from typing import Any, Callable, TypeVar, get_type_hints

from PyOrchestrate.core.capabilities.errors import CapabilityError, ServiceError
from PyOrchestrate.core.capabilities.schema import (
    check_json,
    from_json,
    schema_for,
    to_json,
)

__all__ = [
    "capability",
    "CapabilityError",
    "CapabilitySpec",
    "ErrorSpec",
    "collect_capabilities",
]

F = TypeVar("F", bound=Callable[..., Any])

_ATTRIBUTE = "_pyorchestrate_capability"


@dataclass(frozen=True)
class _Options:
    description: str
    side_effects: bool
    timeout: float
    errors: object


def capability(
    *,
    description: str,
    side_effects: bool = False,
    timeout: float = 30.0,
    errors: Sequence[type[ServiceError]] = (),
) -> Callable[[F], F]:
    """Declare an agent method as a capability an AI client can call.

    The method is returned unchanged and stays callable from the agent's own
    code. The declaration is validated when the capabilities of the class are
    collected, not here.

    Args:
        description: What the capability does, shown to AI clients and to
            whoever reads a gateway Route.
        side_effects: Whether calling it changes the world (not just reads).
        timeout: Seconds the caller waits for the result, counted from when a
            replica takes the call; past it the caller gets a 504. A call not
            started by then is never started; one already running is not
            interrupted and runs to its end. Must be positive.
        errors: The expected errors a caller may receive, those that come from
            another Service included: subclasses of
            :class:`~PyOrchestrate.core.capabilities.ServiceError`, each with a
            ``reason`` of its own. They are shown with their docstring to whoever
            reads the capability. A call never looks at them: one that is not
            here reaches the caller just the same.

    Returns:
        A decorator that attaches the metadata to the method.
    """
    options = _Options(description, side_effects, timeout, errors)

    def decorate(method: F) -> F:
        setattr(method, _ATTRIBUTE, options)
        return method

    return decorate


@dataclass(frozen=True)
class ErrorSpec:
    """An expected error that a capability declares.

    Attributes:
        reason: The code a caller reads.
        description: The docstring of its class, or None.
    """

    reason: str
    description: str | None


@dataclass(frozen=True)
class CapabilitySpec:
    """Everything known about one declared capability.

    Attributes:
        name: The method name.
        description: What the capability does.
        side_effects: Whether calling it changes the world.
        timeout: Seconds the caller waits for the result, from when a replica
            takes the call, before a 504; a call already running is not
            interrupted.
        input_schema: JSON Schema of the arguments object.
        output_schema: JSON Schema of the result.
        hints: Resolved type hints (``"return"`` included); not compared or
            shown in ``repr``.
        errors: The expected errors it declares, in the order written.
    """

    name: str
    description: str
    side_effects: bool
    timeout: float
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    hints: dict[str, Any] = field(compare=False, repr=False)
    errors: tuple[ErrorSpec, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-serializable description (no type hints)."""
        return {
            "name": self.name,
            "description": self.description,
            "side_effects": self.side_effects,
            "timeout": self.timeout,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "errors": [asdict(error) for error in self.errors],
        }

    def check_arguments(self, args: dict[str, Any]) -> None:
        """Check call arguments against the input schema.

        Args:
            args: The arguments by name, as decoded from JSON.

        Raises:
            CapabilityError: With code 400 for an unknown or missing argument
                or a value of the wrong type; the message names the parameter
                (``zone``, ``point.x``).
        """
        for key in args:
            if key not in self.hints or key == "return":
                raise CapabilityError(f"Unknown argument '{key}'", 400)
        for key in self.input_schema["required"]:
            if key not in args:
                raise CapabilityError(f"Missing required argument '{key}'", 400)
        for key, value in args.items():
            check_json(value, self.hints[key], key)

    def build_arguments(self, args: dict[str, Any]) -> dict[str, Any]:
        """Build the keyword arguments of the call, dataclasses included.

        Args:
            args: Arguments already accepted by :meth:`check_arguments`.

        Returns:
            The same arguments, with dataclass parameters constructed.
        """
        return {key: from_json(value, self.hints[key]) for key, value in args.items()}

    def encode_result(self, value: Any) -> Any:
        """Turn the method's return value into JSON-ready data.

        Args:
            value: What the method returned.

        Returns:
            The value, with dataclasses converted to dicts.

        Raises:
            CapabilityError: With code 500 if it does not match the declared
                return type or is not JSON-serializable.
        """
        return to_json(value, self.hints["return"])


_cache: "weakref.WeakKeyDictionary[type, dict[str, CapabilitySpec]]" = (
    weakref.WeakKeyDictionary()
)


def collect_capabilities(agent_class: type) -> dict[str, CapabilitySpec]:
    """Collect the capabilities declared on a class and its bases.

    The MRO is walked from the base classes down, so the most-derived definition of a
    name wins: a subclass that redeclares a capability replaces it, and one that
    overrides it without ``@capability`` drops it. The result is cached per class.

    Args:
        agent_class: The agent class.

    Returns:
        The specs by capability name (the method name).

    Raises:
        TypeError: If a declaration breaks a rule; the message names the class,
            the method and the reason.
    """
    cached = _cache.get(agent_class)
    if cached is not None:
        return dict(cached)
    specs: dict[str, CapabilitySpec] = {}
    for klass in reversed(agent_class.__mro__):
        for name, attribute in vars(klass).items():
            options = getattr(attribute, _ATTRIBUTE, None)
            if isinstance(options, _Options):
                specs[name] = _build_spec(agent_class, name, attribute, options)
            else:
                specs.pop(name, None)  # undecorated override drops the capability
    _cache[agent_class] = specs
    return dict(specs)


def _build_spec(
    agent_class: type, name: str, method: Any, options: _Options
) -> CapabilitySpec:
    where = f"{agent_class.__name__}.{name}"
    try:
        _check_form(method, getattr(agent_class, "_pyorchestrate_async", False))
        return _spec_from_function(name, method, options)
    except TypeError as exc:
        raise TypeError(f"Invalid capability {where}: {exc}") from None
    except RecursionError:
        raise TypeError(
            f"Invalid capability {where}: recursive types are not supported"
        ) from None


def is_coroutine(function: Any) -> bool:
    """Tell whether a function is an ``async def``, or a decorator hides one."""
    return any(map(inspect.iscoroutinefunction, (function, inspect.unwrap(function))))


def _check_form(method: Any, wants_async: bool) -> None:
    """Refuse a method that the agent has no way to run."""
    if not inspect.isfunction(method):
        raise TypeError("a capability must be a plain method")
    if wants_async and not is_coroutine(method):
        raise TypeError("in an AsyncAgent a capability is an 'async def'")
    if not wants_async and inspect.iscoroutinefunction(method):
        raise TypeError("only an AsyncAgent runs an 'async def', use a plain 'def'")


def _spec_from_function(name: str, method: Any, options: _Options) -> CapabilitySpec:
    if not options.description.strip():
        raise TypeError("the description must not be empty")
    if not options.timeout > 0:
        raise TypeError(f"the timeout must be positive, got {options.timeout!r}")
    parameters = list(inspect.signature(method).parameters.values())[1:]
    for parameter in parameters:
        _check_parameter(parameter)
    if inspect.signature(method).return_annotation is inspect.Signature.empty:
        raise TypeError("the return type is not annotated")
    try:
        hints = get_type_hints(method)
    except Exception as exc:
        raise TypeError(f"cannot resolve the type hints: {exc}") from None
    properties: dict[str, Any] = {}
    for parameter in parameters:
        properties[parameter.name] = _schema(parameter.name, hints[parameter.name])
    required = [p.name for p in parameters if p.default is inspect.Parameter.empty]
    return CapabilitySpec(
        name=name,
        description=options.description,
        side_effects=options.side_effects,
        timeout=options.timeout,
        input_schema={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        output_schema=_schema("return", hints["return"]),
        hints=hints,
        errors=_error_specs(options.errors),
    )


def _error_specs(errors: object) -> tuple[ErrorSpec, ...]:
    if not isinstance(errors, (list, tuple)):
        raise TypeError(f"errors must be a list, got {errors!r}")
    specs: dict[str, ErrorSpec] = {}
    for item in errors:
        if (
            not isinstance(item, type)
            or not issubclass(item, ServiceError)
            or item is ServiceError
        ):
            raise TypeError(f"in errors, {item!r} is not a subclass of ServiceError")
        if item.reason in specs:
            raise TypeError(f"in errors, two have the reason '{item.reason}'")
        doc = item.__doc__ and inspect.cleandoc(item.__doc__)
        specs[item.reason] = ErrorSpec(item.reason, doc or None)
    return tuple(specs.values())


def _check_parameter(parameter: inspect.Parameter) -> None:
    kind = parameter.kind
    if kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
        raise TypeError(f"'{parameter}' is not supported: no *args or **kwargs")
    if kind is parameter.POSITIONAL_ONLY:
        raise TypeError(f"parameter '{parameter.name}' must not be positional-only")
    if parameter.annotation is inspect.Parameter.empty:
        raise TypeError(f"parameter '{parameter.name}' is not annotated")


def _schema(label: str, annotation: Any) -> dict[str, Any]:
    try:
        return schema_for(annotation)
    except TypeError as exc:
        raise TypeError(f"'{label}': {exc}") from None
