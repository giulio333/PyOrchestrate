"""The MCP server as an MCP client runs it: a child process spoken to on stdio."""

import asyncio
import json
import sys
import threading
import time

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from PyOrchestrate import __version__  # noqa: E402
from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent  # noqa: E402
from PyOrchestrate.core.capabilities import capability  # noqa: E402
from PyOrchestrate.core.orchestrator.orchestrator import (  # noqa: E402
    Orchestrator,
    RunMode,
)
from PyOrchestrate.mcp_server.__main__ import build_parser  # noqa: E402
from test.submitting import free_address  # noqa: E402

pytestmark = pytest.mark.slow

READ_TOOLS = {
    "list_agents",
    "agent_status",
    "history",
    "list_workloads",
    "workload_status",
    "reported_state",
    "stats",
    "history_stats",
    "list_capabilities",
}


class Worker(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.05)


@pytest.fixture
def orchestrator(address):
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
        ),
        name="mcp_stdio_orchestrator",
    )
    result.start()
    result.apply(DeploymentSpec("worker", AgentTemplate(Worker), 1))
    joiner = threading.Thread(target=result.join, daemon=True)
    joiner.start()
    yield result
    result.shutdown()
    joiner.join(timeout=10)


def run_session(args: list, scenario):
    """Start `python -m PyOrchestrate.mcp_server` with `args` and run `scenario`."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "PyOrchestrate.mcp_server", *args]
    )

    async def main():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                return initialized, await scenario(session)

    return asyncio.run(asyncio.wait_for(main(), timeout=60))


def test_parser_defaults():
    args = build_parser().parse_args([])

    assert args.address == "tcp://127.0.0.1:5555"
    assert args.allow_control is False
    assert args.timeout == 5.0


def test_stdio_process_without_orchestrator():
    async def scenario(session):
        tools = await session.list_tools()
        result = await session.call_tool("list_agents", {})
        return {tool.name for tool in tools.tools}, result

    _, (names, result) = run_session(
        ["--address", free_address(), "--timeout", "0.5"], scenario
    )

    assert names == READ_TOOLS
    assert result.is_error is True
    assert "Cannot reach orchestrator" in result.content[0].text


def test_stdio_process_with_running_orchestrator(orchestrator, address):
    async def scenario(session):
        tools = await session.list_tools()
        result = await session.call_tool("list_agents", {})
        return {tool.name for tool in tools.tools}, result

    _, (names, result) = run_session(
        ["--address", address, "--allow-control"], scenario
    )

    assert names == READ_TOOLS | {"scale_workload", "cancel_job", "run_job"}
    assert result.is_error is False
    assert "worker" in result.content[0].text


@pytest.mark.parametrize("value", ["0", "-1"])
def test_parser_rejects_a_timeout_that_is_not_positive(value):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--timeout", value])


def test_stdio_process_reports_the_package_version():
    async def scenario(session):
        return None

    initialized, _ = run_session(["--address", free_address()], scenario)

    assert initialized.server_info.name == "PyOrchestrate"
    assert initialized.server_info.version == __version__


class Sensors(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Echo a zone.")
    def echo(self, zone: str) -> str:
        return zone


@pytest.fixture
def capability_orchestrator(address):
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            check_interval=0.1,
        ),
        name="mcp_stdio_capability_orchestrator",
    )
    result.start()
    for name in ("sensors", "hidden"):
        result.apply_service(ServiceSpec(name, "sensors"))
    result.apply(DeploymentSpec("sensors", AgentTemplate(Sensors), 1))
    joiner = threading.Thread(target=result.join, daemon=True)
    joiner.start()
    deadline = time.monotonic() + 10
    while not result.capability_broker.is_ready("sensors"):
        assert time.monotonic() < deadline, "sensors never became ready"
        time.sleep(0.05)
    yield result
    result.shutdown()
    joiner.join(timeout=10)


def test_stdio_process_lists_and_calls_a_capability_tool(
    capability_orchestrator, address
):
    async def scenario(session):
        tools = await session.list_tools()
        result = await session.call_tool("sensors__echo", {"zone": "A"})
        return {tool.name: tool for tool in tools.tools}, result

    _, (tools, result) = run_session(
        ["--address", address, "--service", "sensors"], scenario
    )

    assert set(tools) == READ_TOOLS | {"sensors__echo"}
    assert tools["sensors__echo"].description == "Echo a zone."
    assert result.is_error is False
    assert json.loads(result.content[0].text) == "A"
