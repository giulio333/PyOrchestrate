import asyncio
import json
import logging
import threading
import time
from typing import Iterator

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, ServiceSpec
from PyOrchestrate.core.agent import LoopingThreadAgent  # noqa: E402
from PyOrchestrate.core.capabilities import ServiceError, capability  # noqa: E402
from PyOrchestrate.core.orchestrator.orchestrator import (  # noqa: E402
    Orchestrator,
    RunMode,
)
from PyOrchestrate.mcp_server import create_server  # noqa: E402
from PyOrchestrate.mcp_server.server import tool_name  # noqa: E402
from test.submitting import free_address  # noqa: E402
from test.test_workload_lifecycle import Finite  # noqa: E402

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


def make_orchestrator(address: str, **config) -> Orchestrator:
    # Without its name MCP can only look, whatever the CLI may do.
    config.setdefault("allowed_commands", {"mcp": "development"})
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            **config,
        ),
        name="mcp_orchestrator",
    )
    result.start()
    result.apply(DeploymentSpec("worker", AgentTemplate(Worker), 1))
    result.apply(DeploymentSpec("helper", AgentTemplate(Worker), 1))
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
def orchestrator(address):
    yield from running(make_orchestrator(address))


def list_tools(server):
    return asyncio.run(server.list_tools())


def tool_names(server) -> set:
    return {tool.name for tool in list_tools(server)}


def call(server, name: str, arguments: dict):
    """Call a tool in-process and return its result decoded from JSON."""
    result = asyncio.run(server.call_tool(name, arguments))
    return json.loads(result.content[0].text)


def test_read_only_tools_are_listed(orchestrator, address):
    assert tool_names(create_server(address)) == READ_TOOLS


def test_read_only_tools_are_annotated_as_read_only(orchestrator, address):
    for tool in list_tools(create_server(address)):
        assert tool.annotations.read_only_hint is True


def test_list_agents_returns_registered_agent(orchestrator, address):
    result = call(create_server(address), "list_agents", {})

    assert "worker" in json.dumps(result)


def test_list_agents_gives_the_model_no_value_of_a_config(orchestrator, address):
    class Client(Worker):
        class Config(Worker.Config):
            api_key: str

        config: Config

    template = AgentTemplate(Client, config=Client.Config(api_key="sk-secret"))
    orchestrator.apply(DeploymentSpec("client", template, 1))

    told = json.dumps(call(create_server(address), "list_agents", {}))

    assert '"client"' in told
    assert "sk-secret" not in told


def test_agent_status_of_unknown_agent_is_tool_error(orchestrator, address):
    with pytest.raises(ToolError, match="ghost"):
        call(create_server(address), "agent_status", {"name": "ghost"})


def test_agent_status_without_name_describes_the_orchestrator(orchestrator, address):
    result = call(create_server(address), "agent_status", {})

    assert result["command_zmq_address"] == address


def test_history_rejects_out_of_range_last(orchestrator, address):
    server = create_server(address)
    for bad in (0, 1001):
        with pytest.raises(ToolError):
            call(server, "history", {"last": bad})


def test_history_filters_by_agent(orchestrator, address):
    result = call(create_server(address), "history", {"agent": "worker", "last": 20})

    assert result["events"]
    assert all(event["agent"] == "worker" for event in result["events"])


CONTROL_TOOLS = {"scale_workload", "cancel_job", "run_job"}


@pytest.fixture
def production_orchestrator(address):
    yield from running(make_orchestrator(address, allowed_commands="production"))


def status(server, name: str) -> dict:
    return call(server, "agent_status", {"name": name})


def wait_until(predicate, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(f"condition not met within {timeout}s")


def test_control_tools_hidden_without_allow_control(orchestrator, address):
    assert not tool_names(create_server(address)) & CONTROL_TOOLS


def test_control_tools_listed_with_allow_control_and_not_read_only(
    orchestrator, address
):
    tools = list_tools(create_server(address, allow_control=True))
    control = {tool.name: tool for tool in tools if tool.name in CONTROL_TOOLS}

    assert set(control) == CONTROL_TOOLS
    assert all(t.annotations.read_only_hint is False for t in control.values())
    # Only the replica target can be set back.
    assert control["scale_workload"].annotations.destructive_hint is False
    assert control["cancel_job"].annotations.destructive_hint is True
    # It carries out the work of the Job, once more for each call.
    assert control["run_job"].annotations.destructive_hint is True
    assert control["run_job"].annotations.idempotent_hint is not True


def test_control_denied_by_orchestrator_is_tool_error(production_orchestrator, address):
    server = create_server(address, allow_control=True)

    with pytest.raises(ToolError, match="403"):
        call(server, "cancel_job", {"name": "worker"})


def test_run_job_runs_an_ended_job_again(orchestrator, address):
    orchestrator.apply(JobSpec("report", AgentTemplate(Finite)))
    wait_until(lambda: orchestrator.workload("report").result is not None, timeout=5)
    server = create_server(address, allow_control=True)
    first = call(server, "workload_status", {"name": "report"})

    second = call(server, "run_job", {"name": "report"})

    assert second["workload_id"] != first["workload_id"]
    with pytest.raises(ToolError, match="409: 'worker' is not a Job"):
        call(server, "run_job", {"name": "worker"})


def test_unreachable_orchestrator_is_tool_error():
    server = create_server(free_address(), timeout=0.5)

    with pytest.raises(ToolError, match="Cannot reach orchestrator"):
        call(server, "list_agents", {})


def test_shutdown_is_never_exposed(orchestrator, address):
    for allow in (False, True):
        names = tool_names(create_server(address, allow_control=allow))
        assert not any("shutdown" in name for name in names)


def test_scale_is_visible_to_a_read_only_client(orchestrator, address):
    control = create_server(address, allow_control=True)
    reader = create_server(address)
    assert (
        call(control, "scale_workload", {"name": "worker", "replicas": 0})[
            "desired_replicas"
        ]
        == 0
    )
    assert call(reader, "workload_status", {"name": "worker"})["desired_replicas"] == 0
    assert (
        call(control, "scale_workload", {"name": "worker", "replicas": 1})[
            "desired_replicas"
        ]
        == 1
    )
    wait_until(
        lambda: call(reader, "workload_status", {"name": "worker"})["active"] == 1,
        timeout=5,
    )


@pytest.mark.parametrize("timeout", [0, -1])
def test_create_server_rejects_a_timeout_that_is_not_positive(timeout):
    with pytest.raises(ValueError, match="timeout"):
        create_server(free_address(), timeout=timeout)


def test_stop_unknown_agent_is_tool_error(orchestrator, address):
    server = create_server(address, allow_control=True)

    with pytest.raises(ToolError, match="ghost"):
        call(server, "cancel_job", {"name": "ghost"})


def test_stats_reports_each_agent(orchestrator, address):
    result = call(create_server(address), "stats", {})

    assert {agent["name"] for agent in result["agents"]} >= {"worker", "helper"}


def test_history_can_leave_out_the_calls(orchestrator, address):
    result = call(create_server(address), "history", {"calls": False})

    assert result["filters"]["calls"] is False


def test_history_stats_filters_by_agent(orchestrator, address):
    result = call(create_server(address), "history_stats", {"agent": "worker"})

    assert result["agent_filter"] == "worker"
    assert "statistics" in result


class TooLong(ServiceError):
    """The text is too long."""

    reason = "too_long"


class Closed(ServiceError):
    reason = "closed"


class Sensors(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Current readings by zone.")
    def current(self) -> dict[str, float]:
        return {"A": 41.0, "B": 18.0}

    @capability(description="Echo a zone.")
    def echo(self, zone: str) -> str:
        return zone


class Valve(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Open the valve of a zone.", side_effects=True)
    def open(self, zone: str) -> str:
        return f"open {zone}"


class Echo(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Echo a text.", errors=[TooLong, Closed])
    def echo(self, text: str) -> str:
        if text == "bug":
            raise RuntimeError("broken")
        if len(text) > 5:
            raise TooLong("5 at most", data={"most": 5})
        return text


class Slow(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.")
    def wait(self, seconds: float) -> str:
        time.sleep(seconds)
        return "done"


def capability_orchestrator(agents: dict, replicas: int = 1, **config) -> Iterator[str]:
    """Serve `agents` (name -> class) and yield the address once all are ready."""
    address = free_address()
    orchestrator = make_capability_orchestrator(address, agents, replicas, **config)
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        for name in agents:
            workload = f"{name} workers"
            wait_until(
                lambda: orchestrator.workload(workload).ready == replicas, timeout=10
            )
        yield address
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


def make_capability_orchestrator(
    address: str, agents: dict, replicas: int = 1, **config
) -> Orchestrator:
    config.setdefault("allowed_commands", {"mcp": "development"})
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            **config,
        ),
        name="mcp_capability_orchestrator",
    )
    result.start()
    for name, agent_class in agents.items():
        result.apply_service(ServiceSpec(name, f"{name} workers"))
        result.apply(
            DeploymentSpec(f"{name} workers", AgentTemplate(agent_class), replicas)
        )
    return result


@pytest.fixture
def orch() -> Iterator[str]:
    yield from capability_orchestrator({"sensors": Sensors, "valve": Valve})


def tools_by_name(server) -> dict:
    return {tool.name: tool for tool in list_tools(server)}


def test_capability_tools_are_listed_with_schema(orch):
    tools = tools_by_name(create_server(orch))
    spec = next(
        entry
        for service in call(create_server(orch), "list_capabilities", {})["services"]
        if service["name"] == "sensors"
        for entry in service["capabilities"]
        if entry["name"] == "current"
    )

    tool = tools["sensors__current"]
    assert tool.input_schema == spec["input_schema"]
    assert tool.description == "Current readings by zone."
    assert tool.annotations.read_only_hint is True
    assert "sensors__echo" in tools
    assert READ_TOOLS <= set(tools)


def test_side_effect_capabilities_only_with_allow_control(orch):
    assert "valve__open" not in tool_names(create_server(orch))

    tool = tools_by_name(create_server(orch, allow_control=True))["valve__open"]

    assert tool.annotations.read_only_hint is False
    assert tool.annotations.destructive_hint is True


def test_hidden_side_effect_capability_cannot_be_called(orch):
    with pytest.raises(ToolError, match="Unknown tool"):
        call(create_server(orch), "valve__open", {"zone": "A"})


def test_calling_a_capability_tool_returns_the_result(orch):
    server = create_server(orch, allow_control=True)

    assert call(server, "sensors__current", {}) == {"A": 41.0, "B": 18.0}
    assert call(server, "sensors__echo", {"zone": "B"}) == "B"
    assert call(server, "valve__open", {"zone": "A"}) == "open A"


def test_calling_a_capability_tool_before_listing_reads_the_list(orch):
    server = create_server(orch)

    assert call(server, "sensors__echo", {"zone": "C"}) == "C"


def test_capability_error_is_a_tool_error(orch):
    server = create_server(orch)
    list_tools(server)

    with pytest.raises(ToolError, match="400"):
        call(server, "sensors__echo", {"zone": 5})


def test_unreachable_orchestrator_lists_only_static_tools():
    assert tool_names(create_server(free_address(), timeout=0.5)) == READ_TOOLS


def test_list_capabilities_tool(orch):
    server = create_server(orch)

    every = call(server, "list_capabilities", {})
    valve = call(server, "list_capabilities", {"service": "valve"})

    assert [entry["name"] for entry in every["services"]] == ["sensors", "valve"]
    assert every["without_service"] == []
    assert [entry["name"] for entry in valve["services"]] == ["valve"]
    assert valve["services"][0]["replicas"][0]["state"] == "running"
    with pytest.raises(ToolError, match="404"):
        call(server, "list_capabilities", {"service": "nobody"})


@pytest.fixture
def several() -> Iterator[str]:
    """Two replicas of each, and a long line."""
    yield from capability_orchestrator(
        {"sensors": Sensors, "slow": Slow}, replicas=2, service_max_pending=60
    )


def test_replicas_are_one_tool(several):
    names = [tool.name for tool in list_tools(create_server(several))]

    assert [name for name in names if name.endswith("__current")] == [
        "sensors__current"
    ]


def test_only_the_chosen_services_are_shown(orch, caplog):
    server = create_server(
        orch, allow_control=True, services=["valve", "not registered"]
    )

    with caplog.at_level(logging.WARNING, logger="PyOrchestrate.mcp_server.server"):
        names = tool_names(server)

    assert "valve__open" in names
    assert not [name for name in names if name.startswith("sensors__")]
    assert any("not registered" in record.getMessage() for record in caplog.records)
    listed = call(server, "list_capabilities", {})
    assert [entry["name"] for entry in listed["services"]] == ["valve"]
    assert "without_service" not in listed
    for name in ("list_capabilities", "sensors__current"):
        with pytest.raises(ToolError):
            call(server, name, {"service": "sensors"})


class Quick(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Answer at once.", timeout=0.2)
    def work(self) -> str:
        return "quick"


class Thorough(Quick):
    @capability(description="Take some time.", timeout=5.0)
    def work(self) -> str:
        time.sleep(1.0)
        return "thorough"


class Dangerous(Quick):
    @capability(description="Change the world.", side_effects=True)
    def work(self) -> str:
        return "done"


@pytest.fixture
def changing() -> Iterator[tuple[Orchestrator, str]]:
    address = free_address()
    orchestrator = make_capability_orchestrator(
        address, {"desk": Quick}, min_ready_time=0.1
    )
    wait_until(lambda: orchestrator.workload("desk workers").ready == 1, timeout=10)
    try:
        yield orchestrator, address
    finally:
        orchestrator.shutdown()


def replace(orchestrator: Orchestrator, agent_class: type) -> None:
    """Put another class behind the Service, as a new version would."""
    name = "desk workers"
    orchestrator.apply(DeploymentSpec(name, AgentTemplate(agent_class), 1))
    orchestrator.rollout(name)
    wait_until(
        lambda: [entry.agent_class for entry in orchestrator.memory.agents]
        == [agent_class]
        and orchestrator.workload(name).ready == 1,
        timeout=10,
    )


def test_a_listed_tool_follows_the_new_timeout(changing, monkeypatch):
    orchestrator, address = changing
    monkeypatch.setattr("PyOrchestrate.mcp_server.server._INVOKE_MARGIN", 0.1)
    server = create_server(address, timeout=0.5)
    list_tools(server)

    replace(orchestrator, Thorough)

    assert call(server, "desk__work", {}) == "thorough"


def test_a_listed_tool_that_gained_side_effects_needs_the_control(changing):
    orchestrator, address = changing
    server = create_server(address)
    list_tools(server)

    replace(orchestrator, Dangerous)

    with pytest.raises(ToolError, match="--allow-control"):
        call(server, "desk__work", {})
    assert call(create_server(address, allow_control=True), "desk__work", {}) == "done"


def test_a_call_with_no_answer_may_still_be_running(several, monkeypatch):
    server = create_server(several, timeout=0.3)
    # The server gives up before the orchestrator answers.
    monkeypatch.setattr("PyOrchestrate.mcp_server.server._INVOKE_MARGIN", -60.0)

    with pytest.raises(ToolError, match="may still be running"):
        call(server, "slow__wait", {"seconds": 1.0})


@pytest.mark.slow
def test_slow_capabilities_do_not_hold_the_other_tools(several):
    server = create_server(several)

    async def scene() -> float:
        # More than the 40 threads that everything else shares: in the queue behind
        # them, the calls below would wait for two seconds.
        calls = [
            asyncio.create_task(server.call_tool("slow__wait", {"seconds": 0.2}))
            for _ in range(60)
        ]
        await asyncio.sleep(0.3)
        started = time.monotonic()
        await server.list_tools()
        await server.call_tool("history", {"last": 1})
        elapsed = time.monotonic() - started
        await asyncio.gather(*calls)
        return elapsed

    assert asyncio.run(scene()) < 1.2


@pytest.mark.parametrize(
    "name, expected",
    [
        ("my.agent", "my_agent__echo"),
        ("two words", "two_words__echo"),
        ("caf\u00e9-1", "caf_-1__echo"),
        ("x" * 58, "x" * 58 + "__echo"),
        ("x" * 59, None),
        ("x" * 70, None),
    ],
)
def test_tool_name_sanitising(name, expected):
    assert tool_name(name, "echo") == expected


@pytest.fixture
def orch_with_my_dot_agent_and_my_underscore_agent() -> Iterator[str]:
    yield from capability_orchestrator({"my.agent": Echo, "my_agent": Echo})


def test_colliding_tool_names_are_skipped(
    orch_with_my_dot_agent_and_my_underscore_agent, caplog
):
    server = create_server(orch_with_my_dot_agent_and_my_underscore_agent)

    with caplog.at_level(logging.WARNING, logger="PyOrchestrate.mcp_server.server"):
        names = [tool.name for tool in list_tools(server)]

    assert names.count("my_agent__echo") == 1
    assert any("my_agent__echo" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("replicas", [True, "1"])
def test_mcp_rejects_non_integer_replica_counts(orchestrator, replicas, address):
    server = create_server(address, allow_control=True)
    with pytest.raises(ToolError):
        call(server, "scale_workload", {"name": "worker", "replicas": replicas})
    assert orchestrator.workload("worker").desired_replicas == 1


@pytest.fixture
def echo() -> Iterator[str]:
    yield from capability_orchestrator({"echo": Echo})


def test_the_expected_errors_are_in_the_description(echo):
    tool = tools_by_name(create_server(echo))["echo__echo"]
    assert tool.description == (
        "Echo a text.\n\nExpected errors:\n- too_long: The text is too long.\n- closed"
    )


def test_an_expected_error_is_a_result_with_its_parts(echo):
    server = create_server(echo)
    result = asyncio.run(server.call_tool("echo__echo", {"text": "too long"}))
    assert result.is_error
    assert result.content[0].text == "too_long: 5 at most"
    assert result.structured_content == {
        "reason": "too_long",
        "message": "5 at most",
        "data": {"most": 5},
    }
    with pytest.raises(ToolError, match="^500: RuntimeError: broken$"):
        call(server, "echo__echo", {"text": "bug"})
