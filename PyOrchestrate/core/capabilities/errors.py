"""Error raised by capability declaration, validation and encoding."""

from __future__ import annotations

__all__ = ["CapabilityError"]


class CapabilityError(Exception):
    """A capability call or result that cannot be accepted.

    Attributes:
        code: HTTP-style status code, for instance 400 for bad arguments,
            500 for a result that does not match the declared type; the
            orchestrator's broker also uses 403, 404, 409, 429, 502, 503, 504.
    """

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class AgentStoppingError(CapabilityError):
    """A Service call ended, or refused, because the calling agent stops."""

    def __init__(self) -> None:
        super().__init__(
            "The agent is stopping; a Service call in progress may still take effect",
            503,
        )
