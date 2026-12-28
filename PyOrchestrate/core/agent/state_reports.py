"""What ``BaseAgent.report_state`` does: read a dataclass, and send the last one."""

from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
import math
import os
from threading import Condition, Thread
import time
from typing import Annotated, Any, Literal, get_args, get_origin, get_type_hints
import weakref

from PyOrchestrate.core.capabilities.schema import mismatch, schema_for

INTERVAL = 1.0
"""Seconds between two states sent, as many as between two readings of the console."""
LONGEST_TEXT = 500
"""Characters of a string; the rest is cut."""


@dataclass(frozen=True)
class StateField:
    """A field of the state an agent reports.

    Attributes:
        name: Its name in the dataclass.
        schema: The JSON Schema of its value.
        description: The text in ``Annotated``, or None.
    """

    name: str
    schema: dict[str, Any]
    description: str | None


@dataclass(frozen=True)
class StateReport:
    """A state, as it travels from the agent to the orchestrator."""

    fields: tuple[StateField, ...]
    values: dict[str, Any]
    at: float
    """When it was reported, in seconds since the epoch."""


_Shape = tuple[tuple[StateField, ...], dict[str, Any]]
"""The fields of a dataclass, and their type hints by name."""
_shapes: "weakref.WeakKeyDictionary[type, _Shape]" = weakref.WeakKeyDictionary()


def _is_plain(annotation: Any) -> bool:
    """Tell whether a value of a type that has a schema fits in a cell."""
    kinds = [kind for kind in get_args(annotation) if kind is not type(None)]
    if get_origin(annotation) is Literal:
        return True
    if kinds:  # `T | None`, or a list or a dict, which never are plain.
        return get_origin(annotation) not in (list, dict) and _is_plain(kinds[0])
    return annotation in (int, float, bool, str)


def _shape_of(cls: type) -> _Shape:
    shape = _shapes.get(cls)
    if shape is not None:
        return shape
    try:
        annotated = get_type_hints(cls, include_extras=True)
        hints = get_type_hints(cls)
    except Exception as error:
        raise TypeError(
            f"cannot resolve the types of {cls.__name__}: {error}"
        ) from None
    told = []
    for item in fields(cls):
        if not item.init:
            continue
        name, hint = item.name, hints[item.name]
        try:
            schema = schema_for(hint)
        except (TypeError, RecursionError):
            schema = None
        if schema is None or not _is_plain(hint):
            raise TypeError(
                f"{cls.__name__}.{name} is not int, float, bool, str or Literal, "
                "alone or with None"
            )
        extras = (
            get_args(annotated[name])[1:]
            if get_origin(annotated[name]) is Annotated
            else ()
        )
        text = next((extra for extra in extras if isinstance(extra, str)), None)
        told.append(StateField(name, schema, text))
    shape = _shapes[cls] = (tuple(told), {item.name: hints[item.name] for item in told})
    return shape


def _plain(value: Any) -> Any:
    """Return a value of a built-in type: one of the user may not be importable."""
    if isinstance(value, bool):
        return value
    for kind in (int, float):
        if isinstance(value, kind):
            return kind(value)
    if isinstance(value, str):
        # A lone surrogate, as in the name of some files, has no UTF-8 form.
        text = str.__str__(value).encode("utf-8", "replace").decode()
        return text if len(text) <= LONGEST_TEXT else f"{text[:LONGEST_TEXT]}…"
    return value


def read_state(state: object) -> StateReport:
    """Copy the fields and the values of a state.

    Args:
        state: An instance of a dataclass.

    Raises:
        TypeError: If it is not one, or a field has a type that is not supported or
            a value of another type.
        ValueError: If a value is NaN or infinite.
    """
    if isinstance(state, type) or not is_dataclass(state):
        told = state.__name__ if isinstance(state, type) else type(state).__name__
        raise TypeError(f"the state must be an instance of a dataclass, not {told}")
    name = type(state).__name__
    told_fields, hints = _shape_of(type(state))
    values = {}
    for field, hint in hints.items():
        value = _plain(getattr(state, field))
        if (wrong := mismatch(value, hint, f"{name}.{field}")) is not None:
            raise TypeError(wrong)
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{name}.{field}: {value} is not a finite number")
        values[field] = value
    return StateReport(told_fields, values, time.time())


class StateReports:
    """Sends the last state of an agent, at most once every ``INTERVAL``.

    It travels with the agent and does nothing until ``open``, which is called
    where the agent runs.
    """

    def __init__(self) -> None:
        self._changed = Condition()
        self._send: Callable[[StateReport], None] | None = None
        self._pid = 0
        self._last: StateReport | None = None
        self._thread: Thread | None = None
        self._closed = False

    def __reduce__(self):
        return StateReports, ()  # A process gets a lock of its own.

    def open(self, send: Callable[[StateReport], None]) -> None:
        """Send what is put from now on, from this process.

        Args:
            send: Called with each state in a thread. It must not wait.
        """
        self._send, self._pid = send, os.getpid()

    def put(self, report: StateReport) -> None:
        """Take the place of the state that waits to be sent, if there is one."""
        # Looked at before the lock: a fork copies it, maybe held.
        if self._send is None or os.getpid() != self._pid:
            return
        with self._changed:
            if self._closed:
                return
            self._last = report
            if self._thread is None:
                self._thread = Thread(
                    target=self._run, args=(self._send,), name="StateReports"
                )
                self._thread.daemon = True
                self._thread.start()
            self._changed.notify()

    def close(self) -> None:
        """Send the last state and refuse the next ones."""
        if self._send is None or os.getpid() != self._pid:
            return
        with self._changed:
            self._closed = True
            self._changed.notify()
            thread = self._thread
        if thread is not None:
            thread.join()

    def _run(self, send: Callable[[StateReport], None]) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._last is not None or self._closed)
                report, self._last = self._last, None
                closed = self._closed
            if report is not None:
                send(report)
            if closed:
                return
            with self._changed:
                self._changed.wait_for(lambda: self._closed, INTERVAL)
