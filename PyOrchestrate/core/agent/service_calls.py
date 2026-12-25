"""Find the Service calls written in an agent class, without running anything of it."""

from collections.abc import Iterator
from dataclasses import dataclass
import dis
from pathlib import Path
from types import CodeType, FunctionType
from weakref import WeakKeyDictionary

from PyOrchestrate.core.agent.class_parts import (
    codes_in,
    function_of,
    functions_under,
)
from PyOrchestrate.core.agent.template_info import user_classes

_CALL = "call_service"
# They do nothing to the stack that is of interest here.
_IGNORED = {
    *("CACHE", "EXTENDED_ARG", "KW_NAMES", "NOP", "NOT_TAKEN", "PRECALL", "RESUME"),
}
_JUMPS = {*dis.hasjrel, *dis.hasjabs}
# What pushes values without touching those already there.
_PUSHES = (
    *("LOAD_CONST", "LOAD_FAST", "LOAD_GLOBAL", "LOAD_NAME", "LOAD_DEREF"),
    *("LOAD_CLOSURE", "LOAD_SMALL_INT", "PUSH_NULL"),
)
_ATTRIBUTES = ("LOAD_ATTR", "LOAD_METHOD", "LOAD_SUPER_ATTR")
_Names = tuple[str | None, str | None]
_found: WeakKeyDictionary[type, "tuple[WrittenCall, ...]"] = WeakKeyDictionary()


@dataclass(frozen=True)
class WrittenCall:
    """A ``call_service`` in the code of an agent."""

    service: str | None
    """None when the code chooses it at run time."""
    capability: str | None
    """None when the code chooses it at run time."""
    file: str
    """The name of the file, without its folder."""
    line: int | None


def service_calls(cls: type) -> tuple[WrittenCall, ...]:
    """Return the calls to a Service written in an agent class and in its bases.

    Only names written as text in the call are told: a name that may be another one
    when the agent runs is None. Calls made by functions outside the class are not
    found. The result is kept, as the code of a class does not change.

    Args:
        cls: The agent class.

    Returns:
        The calls, without repetitions; none for a class that cannot be read.
    """
    known = _found.get(cls)
    if known is None:
        try:
            known = tuple(dict.fromkeys(_calls_of(cls)))
        except Exception:  # An instruction of a Python newer than this code.
            known = ()
        _found[cls] = known
    return known


def _calls_of(cls: type) -> Iterator[WrittenCall]:
    for method in _methods(cls):
        for function in functions_under(method):
            file = Path(function.__code__.co_filename).name
            for code in codes_in(function.__code__):
                for service, capability, line in _calls_in(code):
                    yield WrittenCall(service, capability, file, line)


def _methods(cls: type) -> Iterator[FunctionType]:
    """Yield what the user wrote, without the methods that an override replaces."""
    replaced: set[str] = set()
    bases = {base.__name__ for base in cls.__mro__[1:]}
    for owner in user_classes(cls):
        for name, value in vars(owner).items():
            if name in replaced:
                continue
            found = function_of(value)
            if found is not None:
                yield found[1]
            if found is None or not _calls_base(found[1], name, bases):
                replaced.add(name)


def _calls_base(function: FunctionType, name: str, bases: set[str]) -> bool:
    """Tell whether a method uses the one of a base: ``super().name``, ``Base.name``."""
    for item in functions_under(function):
        for code in codes_in(item.__code__):
            listed = _instructions(code)
            for at, found in enumerate(listed):
                if found.argval != name or found.opname not in _ATTRIBUTES:
                    continue
                if found.opname == "LOAD_SUPER_ATTR" or not at:
                    return True
                before = listed[at - 1]
                if before.opname.startswith("LOAD_") and before.argval in bases:
                    return True
                if before.opname == "CALL":  # Of `super`, before Python 3.12.
                    called = listed[at - 2 - (before.arg or 0)]
                    if called.argval == "super":
                        return True
    return False


def _instructions(code: CodeType) -> list[dis.Instruction]:
    return [item for item in dis.get_instructions(code) if item.opname not in _IGNORED]


def _calls_in(code: CodeType) -> Iterator[tuple[str | None, str | None, int | None]]:
    """Yield Service, capability and line of each call in a piece of code."""
    listed = list(dis.get_instructions(code))
    for at, item in enumerate(listed):
        if item.argval == _CALL and item.opname in _ATTRIBUTES:
            line = item.positions.lineno if item.positions else None
            yield *_arguments(code, item, listed[at + 1 :]), line


def _arguments(
    code: CodeType, loaded: dis.Instruction, rest: list[dis.Instruction]
) -> _Names:
    """Return the Service and the capability given to a ``call_service``.

    It follows what the interpreter would have on its stack, from ``call_service`` to
    what takes it. Whatever is not surely a piece of text, or not surely an argument
    of that call, is None.
    """
    # The method, with the object it is bound to when it is called at once.
    effect = dis.stack_effect(loaded.opcode, loaded.arg)
    taken = {"LOAD_ATTR": 1, "LOAD_METHOD": 1, "LOAD_SUPER_ATTR": 3}[loaded.opname]
    stack: list[object] = [None] * (effect + taken)
    keywords: tuple[str, ...] = ()
    for item in rest:
        if item.opname == "KW_NAMES":  # Up to Python 3.12, just before the call.
            keywords = code.co_consts[item.arg or 0]
        if item.opname in _IGNORED:
            continue
        if item.opcode in _JUMPS or item.opname == "SWAP":
            break
        effect = dis.stack_effect(item.opcode, item.arg)
        if item.opname in ("CALL", "CALL_KW"):
            if item.opname == "CALL_KW":  # From Python 3.13, on top of the stack.
                keywords = _as_names(stack.pop())
            count = item.arg or 0
            if count + 2 >= len(stack):
                return _given(stack, count, keywords)
            del stack[len(stack) - count - 2 :]
            stack.append(None)
            keywords = ()
            continue
        if item.opname.startswith(_PUSHES):
            text = item.argval if item.opname.startswith("LOAD_CONST") else None
            stack += [text] * effect
            continue
        # The rest leaves one value, or two for a method, in place of what it takes.
        left = 2 if effect > 0 and item.opname in _ATTRIBUTES else 1
        if left - effect >= len(stack):
            break
        if left > effect:
            del stack[effect - left :]
        stack += [None] * left
    return None, None


def _as_names(value: object) -> tuple[str, ...]:
    return value if isinstance(value, tuple) else ()


def _given(stack: list[object], count: int, keywords: tuple[str, ...]) -> _Names:
    """Return the two names, from the stack at the call that takes ``call_service``.

    Args:
        stack: From ``call_service`` up; what is under it is not known.
        count: How many arguments the call has, those by keyword included.
        keywords: The names of the last ones.
    """
    if len(stack) == count + 2:  # It is what is called.
        arguments = stack[2:]
        first_keyword = count - len(keywords)
        by_name = dict(zip(keywords, arguments[first_keyword:]))
        positional = arguments[:first_keyword]
    elif len(stack) <= count:  # Passed on: what follows it, by position, is for it.
        by_name = {}
        positional = stack[1 : max(1, len(stack) - len(keywords))]
    else:
        return None, None
    names = dict(zip(("service", "capability"), positional)) | by_name
    service, capability = names.get("service"), names.get("capability")
    return (
        service if isinstance(service, str) else None,
        capability if isinstance(capability, str) else None,
    )
