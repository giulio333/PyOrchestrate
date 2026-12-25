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
    names_in,
)
from PyOrchestrate.core.agent.template_info import user_classes

_CALL = "call_service"
# They take no part in the arguments of a call.
_IGNORED = {
    *("CACHE", "EXTENDED_ARG", "KW_NAMES", "NOP", "NOT_TAKEN", "PUSH_NULL", "RESUME"),
}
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
                for service, capability, line in _read(code):
                    yield WrittenCall(service, capability, file, line)


def _methods(cls: type) -> Iterator[FunctionType]:
    """Yield what the user wrote, without the methods that an override replaces."""
    replaced: set[str] = set()
    for owner in user_classes(cls):
        for name, value in vars(owner).items():
            found = function_of(value)
            if found is None or name in replaced:
                continue
            yield found[1]
            if name not in names_in(found[1]):  # It does not call the one of a base.
                replaced.add(name)


def _read(code: CodeType) -> Iterator[tuple[str | None, str | None, int | None]]:
    """Yield Service, capability and line of each call in a piece of code."""
    listed = list(dis.get_instructions(code))
    for at, item in enumerate(listed):
        if item.argval != _CALL or item.opname not in ("LOAD_ATTR", "LOAD_METHOD"):
            continue
        rest = listed[at + 1 :]
        line = item.positions.lineno if item.positions else None
        yield *_names(code, rest), line


def _names(
    code: CodeType, rest: list[dis.Instruction]
) -> tuple[str | None, str | None]:
    """Return Service and capability, given the instructions after ``call_service``."""
    loaded = [item for item in rest if item.opname not in _IGNORED]
    first = _text(loaded)
    # Where the second argument starts is known only after a first one of one step.
    second = _text(loaded[1:]) if first is not None else None
    keywords = _keywords(code, rest)
    if "service" in keywords:
        found = dict(zip(keywords, (first, second)))
        return found.get("service"), found.get("capability")
    if "capability" in keywords and keywords[0] != "capability":
        return first, None
    return first, second


def _text(loaded: list[dis.Instruction]) -> str | None:
    """Return the text loaded first, None if it is a piece of something longer."""
    if not loaded or not loaded[0].opname.startswith("LOAD_CONST"):
        return None
    value, depth = loaded[0].argval, 1
    if not isinstance(value, str):
        return None
    for item in loaded[1:]:
        effect = dis.stack_effect(item.opcode, item.arg, jump=False)
        depth += effect
        if depth < 1:  # The call took it.
            return value
        if depth == 1 and effect <= 0:  # An f-string or an operator did.
            return None
    return None


def _keywords(code: CodeType, rest: list[dis.Instruction]) -> tuple[str, ...]:
    """Return the names of the arguments passed by keyword, up to the next call."""
    for item in rest:
        if item.argval == _CALL:
            break
        names = item.argval
        if item.opname == "KW_NAMES" and item.arg is not None:
            # Python 3.11 tells the index of the constant only.
            names = code.co_consts[item.arg]
        if isinstance(names, tuple) and ("service" in names or "capability" in names):
            return names
    return ()
