"""
Tools of the PyOrchestrate MCP server.

:func:`create_server` builds an MCP server whose tools forward to a running
orchestrator through :func:`PyOrchestrate.client.request`.
"""

import json
from typing import Annotated, Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from PyOrchestrate import __version__
from PyOrchestrate.client import OrchestratorUnavailable, request

_READ_ONLY = ToolAnnotations(read_only_hint=True)
# Not read-only, so MCP clients ask the user before calling them; idempotent
# and not destructive: starting a running agent or stopping a stopped one
# changes nothing, and a stopped agent can be started again.
_CONTROL = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True
)


def _forward(
    address: str, timeout: float, command: str, args: Optional[List[Any]] = None
) -> Dict[str, Any]:
    """Send one command and return its data, or raise a ``ToolError``."""
    try:
        payload = request(address, command, args, sender="mcp_server", timeout=timeout)
    except OrchestratorUnavailable as e:
        raise ToolError(str(e)) from e
    if payload.get("status") != "success":
        raise ToolError(f"{payload.get('code')}: {payload.get('error')}")
    return payload.get("data") or {}


def create_server(
    address: str, *, allow_control: bool = False, timeout: float = 5.0
) -> MCPServer:
    """Build an MCP server exposing the orchestrator at ``address``.

    The read-only tools are always registered; ``start_agent`` and
    ``stop_agent`` only with ``allow_control``, and ``shutdown`` never. The
    orchestrator's ``allowed_commands`` still decide what is permitted: a
    command it denies comes back as a tool error. The orchestrator is not
    contacted here: it may be started after the server, and every tool call
    reports an unreachable orchestrator as a tool error.

    Args:
        address: ZeroMQ address of the orchestrator command interface.
        allow_control: Also register the tools that start and stop agents.
        timeout: Seconds each tool call waits for the orchestrator.

    Returns:
        MCPServer: The server, ready to be run on a transport.

    Raises:
        ValueError: ``timeout`` is not positive.
    """
    if timeout <= 0:
        raise ValueError(f"timeout must be positive, got {timeout}")
    server = MCPServer(
        "PyOrchestrate",
        version=__version__,
        instructions=(
            "Inspect a running PyOrchestrate orchestrator: its agents, their "
            "state and the history of lifecycle events."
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
    ) -> Dict[str, Any]:
        """Return the most recent orchestrator events, optionally for one agent or event name."""
        params: Dict[str, Any] = {"last": last}
        if agent:
            params["agent"] = agent
        if event_name:
            params["event_name"] = event_name
        return send("history", [json.dumps(params)])

    @server.tool(name="history_stats", annotations=_READ_ONLY)
    def history_stats(agent: Optional[str] = None) -> Dict[str, Any]:
        """Return the number of events of each type, optionally for one agent."""
        return send("history-stats", [json.dumps({"agent": agent} if agent else {})])

    @server.tool(name="dependencies", annotations=_READ_ONLY)
    def dependencies() -> Dict[str, Any]:
        """Return the declared dependencies: each agent with the agents it depends on."""
        return send("dependencies")

    @server.tool(name="stats", annotations=_READ_ONLY)
    def stats() -> Dict[str, Any]:
        """Return CPU, memory, threads and uptime of the orchestrator and each agent."""
        return send("stats")

    if allow_control:

        @server.tool(name="start_agent", annotations=_CONTROL)
        def start_agent(name: str) -> Dict[str, Any]:
            """Start a registered agent that is not running."""
            return send("start", [name])

        @server.tool(name="stop_agent", annotations=_CONTROL)
        def stop_agent(name: str) -> Dict[str, Any]:
            """Ask a running agent to stop."""
            return send("stop", [name])

    return server
