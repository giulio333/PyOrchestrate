"""Find the expected errors that a capability raises, without running anything of it."""

import ast
from collections.abc import Iterator
from dataclasses import dataclass
import inspect
from pathlib import Path
import textwrap
from types import FunctionType, ModuleType

from PyOrchestrate.core.agent.class_parts import function_of, written
from PyOrchestrate.core.capabilities.errors import ServiceError

# What is written inside these runs later, or never.
_INNER = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


@dataclass(frozen=True)
class RaisedError:
    """A ``raise`` of a subclass of ``ServiceError``."""

    error: type[ServiceError]
    file: str
    line: int


def raised_errors(cls: type, method: FunctionType) -> tuple[RaisedError, ...]:
    """Return the expected errors that a method of an agent surely lets out.

    The methods of the agent that it calls on ``self`` are read too. In doubt an
    error is left out: under a ``try`` that may catch it, in a function outside the
    class, or chosen when the agent runs.

    Args:
        cls: The agent class.
        method: The method, as the user wrote it.

    Returns:
        What was found, in the order written; nothing where there is no source.
    """
    try:
        return tuple(_read(written(cls), method, {method}))
    except (OSError, TypeError, SyntaxError, ValueError, RecursionError):
        return ()


def _read(
    owners: dict[str, type], function: FunctionType, seen: set[FunctionType]
) -> Iterator[RaisedError]:
    """Yield the errors of a function, then of each method where it is called."""
    code = function.__code__
    source = textwrap.dedent(inspect.getsource(function))
    (definition,) = ast.parse(source).body
    me = code.co_varnames[0] if code.co_argcount else None
    for node in _sure(definition):
        if isinstance(node, ast.Raise):
            error = _error_of(function, node.exc)
            if error is not None:
                line = code.co_firstlineno + node.lineno - 1
                yield RaisedError(error, Path(code.co_filename).name, line)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner, name = node.func.value, node.func.attr
            if not (isinstance(owner, ast.Name) and owner.id == me and name in owners):
                continue
            found = function_of(vars(owners[name])[name])
            if found is not None and found[1] not in seen:
                seen.add(found[1])
                yield from _read(owners, found[1], seen)


def _sure(node: ast.AST) -> Iterator[ast.AST]:
    """Yield what is under a node, without what a ``try`` may catch."""
    for name, value in ast.iter_fields(node):
        if isinstance(node, (ast.Try, ast.TryStar)) and name == "body":
            if node.handlers:
                continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST) and not isinstance(child, _INNER):
                yield child
                yield from _sure(child)


def _error_of(
    function: FunctionType, raised: ast.expr | None
) -> type[ServiceError] | None:
    """Return the class in a ``raise``, if its name is a global of the function."""
    named = raised.func if isinstance(raised, ast.Call) else raised
    module = named.value if isinstance(named, ast.Attribute) else None
    base = named if module is None else module
    if not isinstance(base, ast.Name):
        return None
    code = function.__code__
    if base.id in {*code.co_varnames, *code.co_cellvars, *code.co_freevars}:
        return None
    value = function.__globals__.get(base.id)
    if isinstance(named, ast.Attribute):
        value = vars(value).get(named.attr) if isinstance(value, ModuleType) else None
    if isinstance(value, type) and issubclass(value, ServiceError):
        return None if value is ServiceError else value
    return None
