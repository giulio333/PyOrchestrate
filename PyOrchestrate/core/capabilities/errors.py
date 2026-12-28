"""Error raised by capability declaration, validation and encoding."""

from __future__ import annotations

import json
import re
from typing import Any

__all__ = ["CapabilityError", "ServiceError"]

_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")


class CapabilityError(Exception):
    """A capability call or result that cannot be accepted.

    Attributes:
        code: HTTP-style status code, for instance 400 for bad arguments,
            500 for a result that does not match the declared type; the
            orchestrator's broker also uses 403, 404, 409, 429, 502, 503, 504.
        reason: The stable code of an expected error, see :class:`ServiceError`;
            None for every other error.
        data: What an expected error tells besides its message, or None.
        interrupted: True when the call ended because an agent, or the orchestrator,
            was stopped on purpose: nothing is wrong with the capability.
    """

    reason: str | None = None
    data: Any = None
    interrupted: bool = False

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class ServiceError(CapabilityError):
    """An expected error of a capability, that its caller can act on.

    Raise it, or a subclass with a ``reason`` of its own, from a method declared
    with ``@capability``. The caller receives a ``ServiceError`` with the same
    message, ``reason`` and ``data``, never the subclass, whose code it may not
    have. An agent that does not catch the one it receives from a Service lets it
    through as it is. Any other exception is a bug of the capability, and reaches
    the caller as a :class:`CapabilityError` with code 500.

    Attributes:
        code: Always 422. Tell an expected error by its class or its ``reason``.
        reason: The stable code of the error: lowercase letters, digits and
            underscores, a letter first, 64 characters at most. A subclass that
            does not set it has the one of its base.
        data: A JSON value, or None.
    """

    reason: str = "service_error"

    def __init__(self, message: str, *, data: Any = None) -> None:
        """Create the error.

        Args:
            message: What happened, for a person.
            data: What the caller may need to act: any value that JSON has.

        Raises:
            TypeError: If ``data`` is not JSON serializable.
        """
        super().__init__(message, 422)
        self.data = _json_data(data)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Check the ``reason`` when the class is defined."""
        super().__init_subclass__(**kwargs)
        _check_reason(cls.reason, cls.__name__)


def _check_reason(reason: object, owner: str) -> None:
    if not isinstance(reason, str) or not _REASON.fullmatch(reason):
        raise ValueError(
            f"Invalid reason {reason!r} of {owner}: expected lowercase "
            "letters, digits and underscores, a letter first, 64 at most"
        )


def _json_data(data: Any) -> Any:
    """Return a copy of some data as JSON has it."""
    try:
        return json.loads(json.dumps(data, allow_nan=False))
    except (TypeError, ValueError, RecursionError) as error:
        raise TypeError(
            f"The data of a ServiceError must be JSON serializable: {error}"
        ) from error


def fields_of(error: ServiceError) -> dict[str, Any]:
    """Return what an expected error tells, as it travels in a message.

    Both attributes can be set after the error is made, so they are checked again:
    a message that cannot be sent would leave the caller without an answer.

    Raises:
        ValueError: If the ``reason`` is not valid.
        TypeError: If the ``data`` is not JSON serializable.
    """
    _check_reason(error.reason, type(error).__name__)
    return {"reason": error.reason, "error_data": _json_data(error.data)}


def received_error(
    message: str, code: int, reason: str | None = None, data: Any = None
) -> CapabilityError:
    """Make again an error that arrived in a message.

    Args:
        message: Its text.
        code: Its code, for one that is not expected.
        reason: The one of an expected error, or None.
        data: The one of an expected error.
    """
    if reason is None:
        return CapabilityError(message, code)
    error = ServiceError(message)
    # Checked by the sender: nothing may fail here, where a call waits for it.
    error.reason, error.data = reason, data
    return error


class AgentStoppingError(CapabilityError):
    """A Service call ended, or refused, because the calling agent stops."""

    interrupted = True

    def __init__(self) -> None:
        super().__init__(
            "The agent is stopping; a Service call in progress may still take effect",
            503,
        )
