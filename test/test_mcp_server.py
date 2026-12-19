import asyncio
import json
import threading
import time

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from PyOrchestrate.core.agent import LoopingThreadAgent  # noqa: E402
from PyOrchestrate.core.orchestrator.orchestrator import (  # noqa: E402
    Orchestrator,
    RunMode,
)
from PyOrchestrate.mcp_server import create_server  # noqa: E402

ADDRESS = "tcp://127.0.0.1:5671"
NOBODY = "tcp://127.0.0.1:5669"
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


def make_orchestrator(address: str, **config) -> Orchestrator:
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            **config,
        ),
        name="mcp_orchestrator",
    )
    result.register_agent(Worker, "worker")
    result.register_agent(Worker, "helper")
    result.add_dependency("worker", ["helper"])
    result.start()
    return result


def running(orchestrator: Orchestrator):
    """Run `join()` as an application would: it is the loop that reaps agents."""
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        yield orchestrator
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


@pytest.fixture
def orchestrator():
    yield from running(make_orchestrator(ADDRESS))


def list_tools(server):
    return asyncio.run(server.list_tools())


def tool_names(server) -> set:
    return {tool.name for tool in list_tools(server)}


def call(server, name: str, arguments: dict):
    """Call a tool in-process and return its result decoded from JSON."""
    result = asyncio.run(server.call_tool(name, arguments))
    return json.loads(result.content[0].text)


def test_read_only_tools_are_listed(orchestrator):
    assert tool_names(create_server(ADDRESS)) == READ_TOOLS


def test_read_only_tools_are_annotated_as_read_only(orchestrator):
    for tool in list_tools(create_server(ADDRESS)):
        assert tool.annotations.read_only_hint is True


def test_list_agents_returns_registered_agent(orchestrator):
    result = call(create_server(ADDRESS), "list_agents", {})

    assert "worker" in json.dumps(result)


def test_agent_status_of_unknown_agent_is_tool_error(orchestrator):
    with pytest.raises(ToolError, match="ghost"):
        call(create_server(ADDRESS), "agent_status", {"name": "ghost"})


def test_agent_status_without_name_describes_the_orchestrator(orchestrator):
    result = call(create_server(ADDRESS), "agent_status", {})

    assert result["command_zmq_address"] == ADDRESS


def test_history_rejects_out_of_range_last(orchestrator):
    server = create_server(ADDRESS)
    for bad in (0, 1001):
        with pytest.raises(ToolError):
            call(server, "history", {"last": bad})


def test_history_filters_by_agent(orchestrator):
    result = call(create_server(ADDRESS), "history", {"agent": "worker", "last": 20})

    assert result["events"]
    assert all(event["agent"] == "worker" for event in result["events"])


PROD_ADDRESS = "tcp://127.0.0.1:5672"
CONTROL_TOOLS = {"start_agent", "stop_agent"}


@pytest.fixture
def production_orchestrator():
    yield from running(make_orchestrator(PROD_ADDRESS, allowed_commands="production"))


def status(server, name: str) -> dict:
    return call(server, "agent_status", {"name": name})


def wait_until(predicate, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(f"condition not met within {timeout}s")


def test_control_tools_hidden_without_allow_control(orchestrator):
    assert not tool_names(create_server(ADDRESS)) & CONTROL_TOOLS


def test_control_tools_listed_with_allow_control_and_not_read_only(orchestrator):
    tools = list_tools(create_server(ADDRESS, allow_control=True))
    control = {tool.name: tool for tool in tools if tool.name in CONTROL_TOOLS}

    assert set(control) == CONTROL_TOOLS
    assert all(t.annotations.read_only_hint is False for t in control.values())


def test_control_denied_by_orchestrator_is_tool_error(production_orchestrator):
    server = create_server(PROD_ADDRESS, allow_control=True)

    with pytest.raises(ToolError, match="403"):
        call(server, "stop_agent", {"name": "worker"})


def test_unreachable_orchestrator_is_tool_error():
    server = create_server(NOBODY, timeout=0.5)

    with pytest.raises(ToolError, match="Cannot reach orchestrator"):
        call(server, "list_agents", {})


def test_shutdown_is_never_exposed(orchestrator):
    for allow in (False, True):
        names = tool_names(create_server(ADDRESS, allow_control=allow))
        assert not any("shutdown" in name for name in names)


def test_stop_then_start_agent(orchestrator):
    server = create_server(ADDRESS, allow_control=True)
    wait_until(lambda: status(server, "worker")["alive"], timeout=5)

    call(server, "stop_agent", {"name": "worker"})
    # Stopping is asynchronous: the worker pool keeps tracking the agent until
    # the loop in `join()` reaps it, and `start` answers 409 until then.
    wait_until(
        lambda: not status(server, "worker")["alive"]
        and not status(server, "worker")["started"],
        timeout=5,
    )

    call(server, "start_agent", {"name": "worker"})
    wait_until(lambda: status(server, "worker")["alive"], timeout=5)


def test_start_unknown_agent_is_tool_error(orchestrator):
    server = create_server(ADDRESS, allow_control=True)

    with pytest.raises(ToolError, match="ghost"):
        call(server, "start_agent", {"name": "ghost"})


@pytest.mark.parametrize("timeout", [0, -1])
def test_create_server_rejects_a_timeout_that_is_not_positive(timeout):
    with pytest.raises(ValueError, match="timeout"):
        create_server(NOBODY, timeout=timeout)


def test_stop_unknown_agent_is_tool_error(orchestrator):
    server = create_server(ADDRESS, allow_control=True)

    with pytest.raises(ToolError, match="ghost"):
        call(server, "stop_agent", {"name": "ghost"})


def test_dependencies_lists_declared_dependencies(orchestrator):
    result = call(create_server(ADDRESS), "dependencies", {})

    assert result["dependencies"]["worker"] == ["helper"]


def test_stats_reports_each_agent(orchestrator):
    result = call(create_server(ADDRESS), "stats", {})

    assert {agent["name"] for agent in result["agents"]} >= {"worker", "helper"}


def test_history_stats_filters_by_agent(orchestrator):
    result = call(create_server(ADDRESS), "history_stats", {"agent": "worker"})

    assert result["agent_filter"] == "worker"
    assert "statistics" in result
