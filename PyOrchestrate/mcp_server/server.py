"""
Tools of the PyOrchestrate MCP server.

:func:`create_server` builds an MCP server whose tools forward to a running
orchestrator through :func:`PyOrchestrate.client.request`: a fixed set of
orchestration tools, plus one tool per capability of each Service, read from the
orchestrator every time the client lists the tools.
"""

import json
import logging
import re
from typing import Annotated, Any, Collection, Dict, List, NamedTuple, Optional, Tuple

import anyio
import anyio.to_thread
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    CallToolResult,
    InputRequiredResult,
    TextContent,
    Tool,
    ToolAnnotations,
)
from pydantic import Field, StrictInt

from PyOrchestrate import __version__
from PyOrchestrate._cli_agents import told_error
from PyOrchestrate.client import OrchestratorUnavailable, request

logger = logging.getLogger(__name__)

_READ_ONLY = ToolAnnotations(read_only_hint=True)
# Setting the same replica target twice changes nothing, and it can be set back.
_SCALE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True
)
# A cancelled Job cannot be resumed: run again, it starts from the beginning.
_CANCEL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True
)
# A capability with side effects, or a Job that runs again, changes the world in
# ways the server knows nothing about, so clients are told to treat it as
# destructive.
_SIDE_EFFECTS = ToolAnnotations(read_only_hint=False, destructive_hint=True)

# Tool names allowed by the MCP specification: these characters, at most 64.
_INVALID_TOOL_CHARACTERS = re.compile(r"[^A-Za-z0-9_-]")
_MAX_TOOL_NAME = 64
# Seconds added to a capability's own timeout while waiting for `invoke`, so
# that the orchestrator's 504 arrives before the client gives up.
_INVOKE_MARGIN = 5.0
# Threads for the calls to capabilities, which can last long: apart from those that
# the other tools share, so that these always answer.
_CAPABILITY_THREADS = 100


class _ExpectedError(ToolError):
    """An expected error of a capability, which the model gets in its parts."""

    def __init__(self, reason: str, message: str, data: Any) -> None:
        super().__init__(f"{reason}: {message}")
        self.parts = {"reason": reason, "message": message, "data": data}


def _forward(
    address: str, timeout: float, command: str, args: Optional[List[Any]] = None
) -> Dict[str, Any]:
    """Send one command and return its data, or raise a ``ToolError``."""
    try:
        payload = request(address, command, args, sender="mcp_server", timeout=timeout)
    except OrchestratorUnavailable as e:
        if command == "invoke" and e.timed_out:
            raise ToolError(
                f"No answer within {timeout:g} s; the call may still be running"
            ) from e
        raise ToolError(str(e)) from e
    if payload.get("status") != "success":
        if (reason := payload.get("reason")) is not None:
            raise _ExpectedError(reason, payload["error"], payload["error_data"])
        raise ToolError(f"{payload.get('code')}: {payload.get('error')}")
    return payload.get("data") or {}


def tool_name(service: str, capability: str) -> Optional[str]:
    """Return the MCP tool name of a capability, or ``None`` if it is too long.

    The name is ``<service>__<capability>``, with every character outside
    ``[A-Za-z0-9_-]`` replaced by ``_``.

    Args:
        service: Name of the Service that offers the capability.
        capability: Name of the capability.

    Returns:
        Optional[str]: The tool name, or ``None`` beyond 64 characters.
    """
    name = _INVALID_TOOL_CHARACTERS.sub("_", f"{service}__{capability}")
    return name if len(name) <= _MAX_TOOL_NAME else None


class _Target(NamedTuple):
    """The capability a tool name stands for."""

    service: str
    capability: str


class _CapabilityServer(MCPServer[Any]):
    """An ``MCPServer`` that adds one tool per capability of a Service to its own."""

    def __init__(
        self,
        address: str,
        *,
        allow_control: bool,
        timeout: float,
        services: Optional[Collection[str]],
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._address = address
        self._allow_control = allow_control
        self._timeout = timeout
        self._services = services
        self._limiter = anyio.CapacityLimiter(_CAPABILITY_THREADS)
        self._targets: Dict[str, _Target] = {}

    async def list_tools(self) -> list[Tool]:
        """List the fixed tools and, if the orchestrator answers, the capabilities."""
        static = await super().list_tools()
        reserved = {tool.name for tool in static}
        try:
            tools, targets = await anyio.to_thread.run_sync(
                self._read_capabilities, reserved
            )
        except ToolError as e:
            logger.warning("Capabilities not listed: %s", e)
            return static
        self._targets = targets
        return static + tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Context[Any, Any] | None = None,
    ) -> CallToolResult | InputRequiredResult:
        """Invoke the capability behind ``name``, or call a fixed tool."""
        reserved = {tool.name for tool in await super().list_tools()}
        if name in reserved:
            return await super().call_tool(name, arguments, context)
        target = self._targets.get(name)
        if target is None:
            # A client may call a tool listed by an earlier connection.
            _, self._targets = await anyio.to_thread.run_sync(
                self._read_capabilities, reserved
            )
            target = self._targets.get(name)
        if target is None:
            return await super().call_tool(name, arguments, context)
        try:
            data = await anyio.to_thread.run_sync(
                self._invoke, target, arguments, limiter=self._limiter
            )
        except _ExpectedError as e:
            return CallToolResult(
                content=[TextContent(type="text", text=str(e))],
                structured_content=e.parts,
                is_error=True,
            )
        text = json.dumps(data.get("result"))
        return CallToolResult(content=[TextContent(type="text", text=text)])

    def _invoke(self, target: _Target, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Call a capability, as it is now and not as it was when it was listed.

        A client reads the list once, and a rollout may change what is behind it: the
        timeout, or whether it has side effects.
        """
        timeout = 0.0
        for service in self.read_services(target.service)["services"]:
            for spec in service["capabilities"]:
                if spec["name"] != target.capability:
                    continue
                if spec["side_effects"] and not self._allow_control:
                    raise ToolError(
                        f"403: Capability {target.capability!r} now has side effects, "
                        "and this server runs without --allow-control"
                    )
                timeout = spec["timeout"]
        # The time to wait for a free replica, then the time to run.
        wait = max(self._timeout, 2 * timeout + _INVOKE_MARGIN)
        args = [target.service, target.capability, arguments]
        return _forward(self._address, wait, "invoke", args)

    def read_services(self, name: Optional[str] = None) -> Dict[str, Any]:
        """Ask the orchestrator for its Services, and keep those to be shown.

        Args:
            name: The only one to ask for, or None for all.

        Raises:
            ToolError: The orchestrator is unreachable or refuses the command, or
                this server does not show the Service.
        """
        shown = self._services
        if name is not None and shown is not None and name not in shown:
            raise ToolError(f"404: This server does not show the Service {name!r}")
        args = [] if name is None else [name]
        data = _forward(self._address, self._timeout, "capabilities", args)
        if shown is None or name is not None:
            return data
        services = data.get("services", [])
        for missing in sorted(set(shown) - {entry["name"] for entry in services}):
            logger.warning("Service %r is not registered", missing)
        return {"services": [entry for entry in services if entry["name"] in shown]}

    def _read_capabilities(
        self, reserved: set[str]
    ) -> Tuple[List[Tool], Dict[str, _Target]]:
        """Ask the orchestrator for the capabilities and build their tools.

        Raises:
            ToolError: The orchestrator is unreachable or refuses the command.
        """
        seen = set(reserved)
        tools: List[Tool] = []
        targets: Dict[str, _Target] = {}
        for service in self.read_services()["services"]:
            for spec in service["capabilities"]:
                if spec.get("side_effects") and not self._allow_control:
                    continue
                name = tool_name(service["name"], spec["name"])
                if name is None or name in seen:
                    logger.warning(
                        "Capability %r of Service %r not exposed: tool name %s",
                        spec["name"],
                        service["name"],
                        "too long" if name is None else f"{name!r} already in use",
                    )
                    continue
                seen.add(name)
                tools.append(_capability_tool(name, spec, service))
                targets[name] = _Target(service["name"], spec["name"])
        return tools, targets


def _capability_tool(name: str, spec: Dict[str, Any], service: Dict[str, Any]) -> Tool:
    """Describe one capability of a Service as an MCP tool."""
    description = spec.get("description")
    # Two Services of the same class have the same capabilities: this tells them apart.
    if about := service.get("description"):
        description = f"{description}\n\nService {service['name']}: {about}"
    if errors := spec.get("errors"):
        listed = "\n".join(f"- {told_error(error)}" for error in errors)
        description = f"{description}\n\nExpected errors:\n{listed}"
    return Tool(
        name=name,
        description=description,
        input_schema=spec["input_schema"],
        annotations=_SIDE_EFFECTS if spec.get("side_effects") else _READ_ONLY,
    )


def create_server(
    address: str,
    *,
    allow_control: bool = False,
    timeout: float = 5.0,
    services: Optional[Collection[str]] = None,
) -> MCPServer:
    """Build an MCP server exposing the orchestrator at ``address``.

    The read-only tools, ``list_capabilities`` included, are always
    registered; ``scale_workload``, ``cancel_job`` and ``run_job`` only with
    ``allow_control``, and ``shutdown`` never. The orchestrator's
    ``allowed_commands`` still decide what is permitted: a command it denies
    comes back as a tool error. The orchestrator is not contacted here: it may
    be started after the server, and every tool call reports an unreachable
    orchestrator as a tool error.

    Each capability of a Service is also a tool, named by :func:`tool_name`, read
    from the orchestrator every time the tools are listed: when it does not
    answer, only the fixed tools are listed. A capability with side effects is
    listed only with ``allow_control``. A name that is too long, or already
    taken, is skipped with a warning logged on stderr. The orchestrator chooses the
    replica that answers. The description of the workload behind a Service, if it has
    one, follows that of each capability. Calling a capability tool waits for the longer
    of ``timeout`` and twice the capability's own timeout plus five seconds: the time to
    find a free replica, and the time to run.

    Args:
        address: ZeroMQ address of the orchestrator command interface.
        allow_control: Also register the tools that scale Deployments, cancel Jobs and
            run them again, and list the capabilities with side effects.
        timeout: Seconds each tool call waits for the orchestrator; a
            capability tool may wait longer, as described above.
        services: Names of the only Services to show, or None for all. It limits what
            the model sees, and protects nothing: whoever reaches ``address`` can
            call the others.

    Returns:
        MCPServer: The server, ready to be run on a transport.

    Raises:
        ValueError: ``timeout`` is not positive.
    """
    if timeout <= 0:
        raise ValueError(f"timeout must be positive, got {timeout}")
    server = _CapabilityServer(
        address,
        allow_control=allow_control,
        timeout=timeout,
        services=services,
        name="PyOrchestrate",
        version=__version__,
        instructions=(
            "Inspect a running PyOrchestrate orchestrator: its agents, their "
            "state and the history of lifecycle events. Each capability of a "
            "Service is a tool named <service>__<capability>, answered by any free "
            "replica; list_capabilities shows which replicas are ready."
        ),
    )

    def send(command: str, args: Optional[List[Any]] = None) -> Dict[str, Any]:
        return _forward(address, timeout, command, args)

    @server.tool(name="list_agents", annotations=_READ_ONLY)
    def list_agents() -> Dict[str, Any]:
        """List the registered agents with their type, state and configuration."""
        return send("ps")

    @server.tool(name="agent_status", annotations=_READ_ONLY)
    def agent_status(name: Optional[str] = None) -> Dict[str, Any]:
        """Return the status of one agent, or of the orchestrator when no name is given."""
        return send("status", [name] if name else [])

    @server.tool(name="history", annotations=_READ_ONLY)
    def history(
        last: Annotated[int, Field(ge=1, le=1000)] = 50,
        agent: Optional[str] = None,
        event_name: Optional[str] = None,
        calls: bool = True,
    ) -> Dict[str, Any]:
        """Return the most recent orchestrator events, optionally for one agent or event name.

        Every call to a Service is one, CAPABILITY_INVOKED; calls=false leaves them out.
        """
        params: Dict[str, Any] = {"last": last}
        if agent:
            params["agent"] = agent
        if event_name:
            params["event_name"] = event_name
        if not calls:
            params["calls"] = False
        return send("history", [json.dumps(params)])

    @server.tool(name="history_stats", annotations=_READ_ONLY)
    def history_stats(agent: Optional[str] = None) -> Dict[str, Any]:
        """Return the number of events of each type, optionally for one agent."""
        return send("history-stats", [json.dumps({"agent": agent} if agent else {})])

    @server.tool(name="list_workloads", annotations=_READ_ONLY)
    def list_workloads() -> Dict[str, Any]:
        """List the accepted Deployments and Jobs, with their descriptions."""
        return send("list_workloads")

    @server.tool(name="workload_status", annotations=_READ_ONLY)
    def workload_status(name: str) -> Dict[str, Any]:
        """Return a workload's description, desired state, status and revisions."""
        return send("workload_status", [name])

    @server.tool(name="reported_state", annotations=_READ_ONLY)
    def reported_state(workload: Optional[str] = None) -> Dict[str, Any]:
        """Return the application state that agents report about their own work.

        It is what each replica claimed last, with the time ("at", in seconds since
        the epoch) and the meaning of the fields. "ended" marks what is left of an
        attempt that is over. A replica that never reported is not listed.
        """
        return send("reported_state", [workload] if workload else [])

    @server.tool(name="stats", annotations=_READ_ONLY)
    def stats() -> Dict[str, Any]:
        """Return CPU, memory, threads and uptime of each agent, and how many run."""
        return send("stats")

    @server.tool(name="list_capabilities", annotations=_READ_ONLY)
    def list_capabilities(service: Optional[str] = None) -> Dict[str, Any]:
        """List the capabilities of each Service, or of one, with its replicas."""
        return server.read_services(service or None)

    if allow_control:

        @server.tool(name="scale_workload", annotations=_SCALE)
        def scale_workload(name: str, replicas: StrictInt) -> Dict[str, Any]:
            """Set a Deployment replica target."""
            return send("scale_workload", [name, replicas])

        @server.tool(name="cancel_job", annotations=_CANCEL)
        def cancel_job(name: str) -> Dict[str, Any]:
            """Cancel a Job."""
            return send("cancel_job", [name])

        @server.tool(name="run_job", annotations=_SIDE_EFFECTS)
        def run_job(name: str) -> Dict[str, Any]:
            """Run a Job from the beginning, for the first time or again."""
            return send("run_job", [name])

    return server
