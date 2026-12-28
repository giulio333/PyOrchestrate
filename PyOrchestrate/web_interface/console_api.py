"""Tell the web console which server it talks to and what it may change.

Requires the ``web`` extra.
"""

from collections.abc import Callable
import json
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from PyOrchestrate import __version__

if TYPE_CHECKING:
    from PyOrchestrate.web_interface.server import OrchestratorClient

_NO_CONTROL = "Start pyorchestrate-web with --allow-control to change anything."
_NOT_ALLOWED = (
    "The orchestrator does not allow scale, cancel and run: add scale_workload, "
    "cancel_job and run_job to its command permissions, or use the development "
    "preset."
)
_NOT_TOLD = (
    "The orchestrator does not say what it allows: add commands to its command "
    "permissions."
)
_CLASSES_NOT_ALLOWED = (
    "The orchestrator does not allow agent_classes: add it to its command permissions."
)
_CONNECTIONS_NOT_ALLOWED = (
    "The orchestrator does not allow connections: add it to its command permissions."
)
_STATE_NOT_ALLOWED = (
    "The orchestrator does not allow reported_state: add it to its command "
    "permissions."
)
_LOGS_NOT_ALLOWED = (
    "The orchestrator does not allow logs: add it to its command permissions, or use "
    "the development preset. Lines are collected from the next start on."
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


def _commands_of(client: "OrchestratorClient") -> dict[str, Any] | None:
    """Return the version and the allowed commands, None if it will not say."""
    answer = client.send_command("commands")
    if answer.get("code") == 403:
        return None
    return data_of(answer)


#: Timeout of a capability that does not tell its own: the one of ``@capability``.
_DEFAULT_TIMEOUT = 30.0
#: Seconds waited beyond the time of the call, for the answer to come back.
_INVOKE_MARGIN = 5.0


class InvokeRequest(BaseModel):
    service: str = Field(description="Name of the Service.")
    capability: str = Field(description="Name of the capability.")
    arguments: dict[str, Any] = Field(
        default_factory=dict, description="Arguments by name."
    )


def _capability_timeout(client: "OrchestratorClient", name: str, capability: str):
    """Return the timeout of a capability, the default one where it is not told.

    A lookup that fails is left to ``invoke``, which says why.
    """
    answer = client.send_command("capabilities", [name])
    for service in (answer.get("data") or {}).get("services", []):
        for spec in service.get("capabilities", []):
            if spec.get("name") == capability:
                return float(spec["timeout"])
    return _DEFAULT_TIMEOUT


def _refusal_of(
    client: "OrchestratorClient", command: str, not_allowed: str
) -> HTTPException:
    """Say why a command was refused: one it does not know is a 403 too."""
    answer = client.send_command("commands")
    # Without `commands` there is no telling: a missing permission is likelier.
    if answer.get("code") != 403:
        if command not in data_of(answer)["total_available_commands"]:
            return HTTPException(
                501,
                "The orchestrator is of an earlier version, which has no "
                f"{command} command: update it.",
            )
    return HTTPException(403, not_allowed)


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
        """Return the versions, the orchestrator address and what can be changed."""
        # Asked even without control: a missing orchestrator is always a 503.
        commands = _commands_of(client)
        allowed = None if commands is None else commands["allowed_commands"]
        can_scale = allow_control and "scale_workload" in (allowed or ())
        can_cancel = allow_control and "cancel_job" in (allowed or ())
        can_run = allow_control and "run_job" in (allowed or ())
        read_only = None
        if not allow_control:
            read_only = _NO_CONTROL
        elif allowed is None:
            read_only = _NOT_TOLD
        elif not (can_scale or can_cancel or can_run):
            read_only = _NOT_ALLOWED
        can_invoke = allow_control and "invoke" in (allowed or ())
        return {
            "version": __version__,
            "orchestrator_version": None if commands is None else commands["version"],
            "socket": socket,
            "can_scale": can_scale,
            "can_cancel": can_cancel,
            "can_run": can_run,
            "can_invoke": can_invoke,
            "can_invoke_side_effects": can_invoke
            and "invoke-control" in (allowed or ()),
            "read_only": read_only,
        }

    @app.post("/api/invoke", dependencies=protected, response_model=None)
    def invoke(body: InvokeRequest) -> dict[str, Any] | JSONResponse:
        """Call a capability of a Service and return its result.

        An expected error is a 422 with its ``reason`` and ``data`` besides the
        ``detail`` that every error has.
        """
        if not allow_control:
            raise HTTPException(403, _NO_CONTROL)
        # That long to wait for a free replica, and that long to run.
        limit = 2 * _capability_timeout(client, body.service, body.capability)
        answer = client.send_command(
            "invoke",
            [body.service, body.capability, body.arguments],
            timeout=limit + _INVOKE_MARGIN,
        )
        if (reason := answer.get("reason")) is not None:
            told = {
                "detail": answer["error"],
                "reason": reason,
                "data": answer["error_data"],
            }
            return JSONResponse(told, status_code=422)
        data = data_of(answer)
        return {"replica": data["replica"], "result": data["result"]}

    @app.get("/api/agent-classes", dependencies=protected)
    def get_agent_classes() -> dict[str, Any]:
        """Return how the agent classes in use are made and what connects them."""
        answer = client.send_command("agent_classes")
        if answer.get("code") == 403:
            raise _refusal_of(client, "agent_classes", _CLASSES_NOT_ALLOWED)
        return data_of(answer)

    @app.get("/api/connections", dependencies=protected)
    def get_connections() -> dict[str, Any]:
        """Return how the parts of the orchestrator are connected, and who called."""
        answer = client.send_command("connections")
        if answer.get("code") == 403:
            raise _refusal_of(client, "connections", _CONNECTIONS_NOT_ALLOWED)
        return data_of(answer)

    @app.get("/api/reported-state", dependencies=protected)
    def get_reported_state(workload: str | None = None) -> dict[str, Any]:
        """Return the state that the agents reported last, of all or of a workload."""
        args = [] if workload is None else [workload]
        answer = client.send_command("reported_state", args)
        if answer.get("code") == 403:
            raise _refusal_of(client, "reported_state", _STATE_NOT_ALLOWED)
        return data_of(answer)

    @app.get("/api/logs", dependencies=protected)
    def get_logs(
        workload: str | None = None,
        agent: str | None = None,
        min_level: str | None = None,
        text: str | None = None,
        limit: int | None = None,
        after_seq: int | None = None,
        after_count: int | None = None,
    ) -> dict[str, Any]:
        """Return the newest lines the agents wrote, among those that match."""
        filters = {
            "workload": workload,
            "agent": agent,
            "min_level": min_level,
            "text": text,
            "limit": limit,
            "after_seq": after_seq,
            "after_count": after_count,
        }
        answer = client.send_command("logs", [json.dumps(filters)])
        if answer.get("code") == 403:
            raise _refusal_of(client, "logs", _LOGS_NOT_ALLOWED)
        if answer.get("code") == 503:
            # It answered that it collects nothing: a 503 here means no answer.
            raise HTTPException(409, answer["error"])
        return data_of(answer)
