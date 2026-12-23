"""Tell the web console which server it talks to and what it may change.

Requires the ``web`` extra.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException

from PyOrchestrate import __version__

if TYPE_CHECKING:
    from PyOrchestrate.web_interface.server import OrchestratorClient

_NO_CONTROL = "Start pyorchestrate-web with --allow-control to change anything."
_NOT_ALLOWED = (
    "The orchestrator does not allow scale and cancel: its command permissions "
    "need the development preset."
)


def _allowed_commands(client: "OrchestratorClient") -> list[str]:
    """Return the commands the orchestrator accepts, none if it will not say."""
    answer = client.send_command("commands")
    if answer.get("status") == "success":
        return answer["data"]["allowed_commands"]
    if answer.get("code") == 403:
        return []
    raise HTTPException(
        answer.get("code") or 500, answer.get("error") or "Unknown error"
    )


def add_console_routes(
    app: FastAPI,
    client: "OrchestratorClient",
    *,
    allow_control: bool,
    socket: str,
    auth: Callable | None,
) -> None:
    """Register the endpoints of the web console.

    Args:
        app: The web interface.
        client: Sends the commands to the orchestrator.
        allow_control: Whether to allow changes.
        socket: Address of the orchestrator, as shown to the user.
        auth: The dependency that checks the token, if any.
    """
    protected = [Depends(auth)] if auth is not None else []

    @app.get("/api/console", dependencies=protected)
    def get_console() -> dict[str, Any]:
        """Return the version, the orchestrator address and what can be changed."""
        # Asked even without control: a missing orchestrator is always a 503.
        allowed = _allowed_commands(client)
        can_scale = allow_control and "scale_workload" in allowed
        can_cancel = allow_control and "cancel_job" in allowed
        read_only = None
        if not allow_control:
            read_only = _NO_CONTROL
        elif not (can_scale or can_cancel):
            read_only = _NOT_ALLOWED
        return {
            "version": __version__,
            "socket": socket,
            "can_scale": can_scale,
            "can_cancel": can_cancel,
            "read_only": read_only,
        }
