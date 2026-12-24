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
    "The orchestrator does not allow scale, cancel and rerun: add scale_workload, "
    "cancel_job and rerun_job to its command permissions, or use the development "
    "preset."
)
_NOT_TOLD = (
    "The orchestrator does not say what it allows: add commands to its command "
    "permissions."
)
_CLASSES_NOT_ALLOWED = (
    "The orchestrator does not allow agent_classes: add it to its command permissions."
)
_NO_CLASSES = (
    "The orchestrator is of an earlier version, which has no agent_classes command: "
    "update it."
)


def data_of(answer: dict[str, Any]) -> Any:
    """Return the data of a command's answer, or raise the error it reports.

    Args:
        answer: The response payload sent by the orchestrator.

    Raises:
        HTTPException: With the code of the answer, ``500`` if it has none,
            when the command failed.
    """
    if answer.get("status") != "success":
        raise HTTPException(
            answer.get("code") or 500, answer.get("error") or "Unknown error"
        )
    return answer["data"]


def _allowed_commands(client: "OrchestratorClient") -> list[str] | None:
    """Return the commands the orchestrator accepts, None if it will not say."""
    answer = client.send_command("commands")
    if answer.get("code") == 403:
        return None
    return data_of(answer)["allowed_commands"]


def _refusal_of_classes(client: "OrchestratorClient") -> HTTPException:
    """Say why ``agent_classes`` was refused: an unknown command is a 403 too."""
    answer = client.send_command("commands")
    # Without `commands` there is no telling: a missing permission is likelier.
    if answer.get("code") != 403:
        if "agent_classes" not in data_of(answer)["total_available_commands"]:
            return HTTPException(501, _NO_CLASSES)
    return HTTPException(403, _CLASSES_NOT_ALLOWED)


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
        can_scale = allow_control and "scale_workload" in (allowed or ())
        can_cancel = allow_control and "cancel_job" in (allowed or ())
        can_rerun = allow_control and "rerun_job" in (allowed or ())
        read_only = None
        if not allow_control:
            read_only = _NO_CONTROL
        elif allowed is None:
            read_only = _NOT_TOLD
        elif not (can_scale or can_cancel or can_rerun):
            read_only = _NOT_ALLOWED
        return {
            "version": __version__,
            "socket": socket,
            "can_scale": can_scale,
            "can_cancel": can_cancel,
            "can_rerun": can_rerun,
            "read_only": read_only,
        }

    @app.get("/api/agent-classes", dependencies=protected)
    def get_agent_classes() -> dict[str, Any]:
        """Return how the agent classes in use are made and what connects them."""
        answer = client.send_command("agent_classes")
        if answer.get("code") == 403:
            raise _refusal_of_classes(client)
        return data_of(answer)
