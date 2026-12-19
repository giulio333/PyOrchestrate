"""The MCP server as an MCP client runs it: a child process spoken to on stdio."""

import asyncio
import sys
import threading
import time

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

from PyOrchestrate import __version__  # noqa: E402
from PyOrchestrate.core.agent import LoopingThreadAgent  # noqa: E402
from PyOrchestrate.core.orchestrator.orchestrator import (  # noqa: E402
    Orchestrator,
    RunMode,
)
from PyOrchestrate.mcp_server.__main__ import build_parser  # noqa: E402

ADDRESS = "tcp://127.0.0.1:5673"
NOBODY = "tcp://127.0.0.1:5670"
READ_TOOLS = {
    "list_agents",
    "agent_status",
    "history",
    "dependencies",
    "stats",
    "history_stats",
}


class Worker(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.05)


@pytest.fixture
def orchestrator():
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=ADDRESS,
        ),
        name="mcp_stdio_orchestrator",
    )
    result.register_agent(Worker, "worker")
    result.start()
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
        ["--address", NOBODY, "--timeout", "0.5"], scenario
    )

    assert names == READ_TOOLS
    assert result.is_error is True
    assert "Cannot reach orchestrator" in result.content[0].text


def test_stdio_process_with_running_orchestrator(orchestrator):
    async def scenario(session):
        tools = await session.list_tools()
        result = await session.call_tool("list_agents", {})
        return {tool.name for tool in tools.tools}, result

    _, (names, result) = run_session(
        ["--address", ADDRESS, "--allow-control"], scenario
    )

    assert names == READ_TOOLS | {"start_agent", "stop_agent"}
    assert result.is_error is False
    assert "worker" in result.content[0].text


@pytest.mark.parametrize("value", ["0", "-1"])
def test_parser_rejects_a_timeout_that_is_not_positive(value):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--timeout", value])


def test_stdio_process_reports_the_package_version():
    async def scenario(session):
        return None

    initialized, _ = run_session(["--address", NOBODY], scenario)

    assert initialized.server_info.name == "PyOrchestrate"
    assert initialized.server_info.version == __version__
