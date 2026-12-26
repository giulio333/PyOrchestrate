import json
import socket
import subprocess
import sys
import threading
import time

import pytest

import PyOrchestrate.cli as cli_module
from PyOrchestrate.cli import (
    ArgumentParser,
    CLIConstants,
    CommandClient,
    OutputFormatter,
    StatsCommand,
)
from PyOrchestrate.cli import CLIApplication
from PyOrchestrate import AgentTemplate, DeploymentSpec, ServiceSpec
from PyOrchestrate.core.agent import BaseThreadAgent, LoopingThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.core.orchestrator.event_store import BucketRingStore, EventStore
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from PyOrchestrate.core.utilities.messaging import ServiceMessage


class Worker(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait()


class StubClient:
    """Answers `stats` with a payload built by a real command handler."""

    zmq_address = "tcp://127.0.0.1:5555"

    def __init__(self, handler: CommandHandler):
        self._handler = handler

    def send_command(self, command: str, args=None) -> dict:
        return {"status": "success", "data": self._handler.execute_command(command, [])}


class ProtocolClient:
    """Answers with the payload the orchestrator really puts on the wire.

    Unlike `StubClient` it goes through `execute_command_msg`, so a rejected
    command comes back as the structured error response instead of raising.
    """

    zmq_address = "tcp://127.0.0.1:5555"

    def __init__(self, handler: CommandHandler):
        self._handler = handler

    def send_command(self, command: str, args=None) -> dict:
        request = ServiceMessage.create_command(
            sender="cli", command=command, args=args or []
        )
        return self._handler.execute_command_msg(request).payload


@pytest.fixture
def orchestrator():
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.STOP_ON_EMPTY,
            enable_command_interface=False,
            max_workers=5,
        ),
        name="cli_orchestrator",
    )
    result.start()
    result.apply(DeploymentSpec("worker", AgentTemplate(Worker), 1))
    result.apply(DeploymentSpec("spare", AgentTemplate(Worker), 1))

    yield result

    result.shutdown(timeout=2.0)


@pytest.fixture
def cli_response(orchestrator):
    """Answer commands the way the CLI sees them: as the response payload."""
    handler = CommandHandler(orchestrator)

    def run(command: str, args: list | None = None) -> dict:
        request = ServiceMessage.create_command(
            sender="cli", command=command, args=args or []
        )
        return handler.execute_command_msg(request).payload

    return run


@pytest.fixture
def stats_command(orchestrator):
    return StatsCommand(StubClient(CommandHandler(orchestrator)), OutputFormatter())


def test_starter_template_uses_current_command_interface_config():
    compile(CLIConstants.STARTER_TEMPLATE, "starter.py", "exec")
    assert 'command_zmq_address="tcp://127.0.0.1:5555"' in CLIConstants.STARTER_TEMPLATE
    assert "command_socket_path" not in CLIConstants.STARTER_TEMPLATE


def _run_cli(*args, cwd):
    return subprocess.run(
        [sys.executable, "-m", "PyOrchestrate.cli", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_create_preserves_an_existing_starter(tmp_path):
    _run_cli("create", "demo", cwd=tmp_path).check_returncode()
    starter = tmp_path / "demo" / "starter.py"
    custom_source = "# My starter configuration\n"
    starter.write_text(custom_source, encoding="utf-8")

    result = _run_cli("create", "demo", cwd=tmp_path)

    assert result.returncode != 0
    assert "starter.py" in result.stdout + result.stderr
    assert starter.read_text(encoding="utf-8") == custom_source


def test_generated_starter_accepts_runtime_commands_with_no_agents(tmp_path):
    _run_cli("create", "demo", cwd=tmp_path).check_returncode()
    project = tmp_path / "demo"
    starter = project / "starter.py"
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        address = f"tcp://127.0.0.1:{available.getsockname()[1]}"
    source = starter.read_text(encoding="utf-8")
    starter.write_text(
        source.replace(CLIConstants.DEFAULT_ZMQ_ADDRESS, address), encoding="utf-8"
    )
    cli_options = ("--socket", address, "--format", "json")

    with subprocess.Popen(
        [sys.executable, str(starter)], cwd=project, stdout=subprocess.DEVNULL
    ) as orchestrator_process:
        try:
            history = _run_cli("history", "--type", "INIT", *cli_options, cwd=project)
            assert history.stdout.lstrip().startswith("{"), history.stdout
            init_event = json.loads(history.stdout)["events"][0]
            assert init_event["data"]["run_mode"] == "daemon"

            status = _run_cli("status", *cli_options, cwd=project)
            assert json.loads(status.stdout)["total_agents"] == 0
            shutdown = _run_cli("shutdown", *cli_options, cwd=project)
            assert (
                json.loads(shutdown.stdout)["message"]
                == "Orchestrator shutdown initiated"
            )
            assert orchestrator_process.wait(timeout=10) == 0
        finally:
            if orchestrator_process.poll() is None:
                orchestrator_process.terminate()


def test_history_type_option_is_forwarded_as_event_name():
    parser = ArgumentParser.create_parser()
    args = parser.parse_args(["history", "--type", "AGENT_STARTED", "--last", "5"])

    ArgumentParser.prepare_command_from_args(args)

    params = json.loads(args.command[1])

    assert params["event_name"] == "AGENT_STARTED"
    assert params["last"] == 5


def _capacity_info_with(event_count: int, capacity: int = 100) -> dict:
    """Build a capacity payload from a real store, as the orchestrator does."""
    store = EventStore(capacity=capacity)
    for index in range(event_count):
        store.record(category="orchestrator", event_name=f"event_{index}")

    return store.get_capacity_info()


def test_history_table_formats_event_name_filter():
    output = OutputFormatter._format_history(
        {
            "events": [],
            "count": 0,
            "filters": {"event_name": "AGENT_STARTED"},
            "capacity_info": _capacity_info_with(0),
        }
    )

    assert "Filters: type=AGENT_STARTED" in output


def test_history_table_reports_default_store_usage():
    output = OutputFormatter._format_history(
        {
            "events": [],
            "count": 0,
            "filters": {},
            "capacity_info": _capacity_info_with(3),
        }
    )

    assert "Buffer: 3/100 events" in output


def test_history_stats_table_reports_stored_event_counts():
    output = OutputFormatter._format_history_stats(
        {
            "statistics": {},
            "capacity_info": _capacity_info_with(3),
            "agent_filter": None,
            "timestamp": "2026-01-01T00:00:00",
        }
    )

    assert "Default buffer: 3/100 events" in output
    assert "Retained in all buffers: 3 events" in output


def test_history_stats_table_counts_events_kept_in_a_policy_store():
    """Heartbeats live in their own store; the breakdown must still show them."""
    store = EventStore(
        capacity=100, event_policies={"agent_heartbeat": BucketRingStore(2)}
    )
    for index in range(4):
        store.record(category="orchestrator", event_name="agent_started")
    for index in range(6):
        store.record(
            category="agent", event_name="agent_heartbeat", agent=f"worker-{index % 2}"
        )

    output = OutputFormatter._format_history_stats(
        {
            "statistics": store.stats(),
            "capacity_info": store.get_capacity_info(),
            "agent_filter": None,
            "timestamp": "2026-01-01T00:00:00",
        }
    )

    # The default buffer holds only the 4 non-heartbeat events...
    assert "Default buffer: 4/100 events" in output
    # ...while the breakdown accounts for every event recorded, heartbeats
    # included, even though the bucket store evicted two of them.
    assert "agent_started" in output and "agent_heartbeat" in output
    assert "recorded since start" in output
    breakdown = dict(
        (line.split()[0], int(line.split()[1]))
        for line in output.splitlines()
        if line.startswith("  ")
    )
    assert breakdown == {"agent_started": 4, "agent_heartbeat": 6}


def test_shutdown_is_reported_as_a_message_not_as_raw_json(cli_response):
    output = OutputFormatter.format_response("shutdown", cli_response("shutdown"))

    assert output == "Orchestrator shutdown initiated"


def test_ps_counts_the_registered_agents_not_the_worker_slots(cli_response):
    output = OutputFormatter.format_response("ps", cli_response("ps"))

    assert "2 agents" in output and "(5 worker slots)" in output


def test_table_output_reports_why_a_command_failed(cli_response):
    output = OutputFormatter.format_response(
        "status", cli_response("status", ["ghost"])
    )

    assert output == "Error: Agent ghost not found"


def test_stats_reports_why_the_orchestrator_refused_the_command(orchestrator, capfd):
    """Every `stats` failure printed `Error: Unknown error`: it read `message`.

    The reason travels under `error`, so the one thing the user needed -- which
    commands are allowed -- was the one thing dropped.
    """
    handler = CommandHandler(orchestrator, allowed_commands={"ps"})
    command = StatsCommand(ProtocolClient(handler), OutputFormatter())

    command._display_stats_iteration()

    assert (
        "Error: Command 'stats' is not allowed. Allowed commands: ps"
        in capfd.readouterr().out
    )


def test_stats_does_not_clear_redirected_output(stats_command, capfd):
    stats_command._display_stats_iteration()

    output = capfd.readouterr().out

    assert "\x1b[" not in output  # no clear-screen escapes in a pipe
    assert "AGENT STATS" in output
    assert "worker" in output


def test_orchestrator_status_formats_zmq_address():
    output = OutputFormatter._format_status(
        {
            "total_agents": 0,
            "running_agents": 0,
            "max_workers": 5,
            "waiting_agents": 0,
            "command_interface_enabled": True,
            "command_zmq_address": "tcp://*:5555",
        }
    )

    assert "ZeroMQ Address: tcp://*:5555" in output
    assert "Socket Path" not in output


class Sensors(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Current readings by zone.", timeout=12.0)
    def current(self, zone: str = "A") -> dict:
        return {"zone": zone, "value": 41.0}

    @capability(description="Reset the counters.", side_effects=True)
    def reset(self) -> str:
        return "reset"


class Sleeper(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()
        time.sleep(0.01)

    @capability(description="Sleep, then answer.")
    def wait(self, seconds: float) -> str:
        time.sleep(seconds)
        return "done"


CAPABILITY_ADDRESS = "tcp://127.0.0.1:5740"
LOCKED_ADDRESS = "tcp://127.0.0.1:5741"
BUSY_ADDRESS = "tcp://127.0.0.1:5742"
# Nothing listens here.
UNREACHABLE_ADDRESS = "tcp://127.0.0.1:5743"


def _serve_sensors(address: str, agent_class=Sensors, **config):
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=True,
            command_zmq_address=address,
            check_interval=0.1,
            **config,
        ),
        name="cli_capabilities",
    )
    orchestrator.start()
    orchestrator.apply_service(ServiceSpec("readings", "sensors"))
    orchestrator.apply(DeploymentSpec("sensors", AgentTemplate(agent_class), 1))
    joiner = threading.Thread(target=orchestrator.join, daemon=True)
    joiner.start()
    try:
        deadline = time.monotonic() + 10
        while not orchestrator.capability_broker.is_ready("sensors"):
            assert time.monotonic() < deadline, "agent never became ready"
            time.sleep(0.02)
        yield orchestrator
    finally:
        orchestrator.shutdown()
        joiner.join(timeout=10)


@pytest.fixture(scope="module")
def serving_sensors():
    yield from _serve_sensors(CAPABILITY_ADDRESS)


@pytest.fixture(scope="module")
def locked_sensors():
    yield from _serve_sensors(
        LOCKED_ADDRESS, allowed_commands={"capabilities", "invoke", "ps", "status"}
    )


@pytest.fixture
def busy_sensors():
    """An orchestrator with a slow capability."""
    yield from _serve_sensors(BUSY_ADDRESS, Sleeper)


@pytest.fixture
def sent(monkeypatch):
    """The ``(command, args, timeout)`` of every command the CLI sends."""
    calls = []
    original = CommandClient.send_command

    def record(self, command, args=None, **kwargs):
        calls.append((command, args, kwargs.get("timeout")))
        return original(self, command, args, **kwargs)

    monkeypatch.setattr(CommandClient, "send_command", record)
    return calls


def _cli(*argv: str, capfd) -> str:
    CLIApplication().run(list(argv))
    return capfd.readouterr().out


def test_capabilities_and_invoke_are_parsed():
    parser = ArgumentParser.create_parser()

    listing = parser.parse_args(["capabilities", "readings", "--format", "json"])
    call = parser.parse_args(
        ["invoke", "readings", "current", "--args", '{"zone": "B"}', "--timeout", "5"]
    )
    default_call = parser.parse_args(["invoke", "readings", "current"])

    assert listing.service == "readings" and listing.format == "json"
    assert parser.parse_args(["capabilities"]).service is None
    assert call.args == {"zone": "B"} and call.timeout == 5.0
    assert default_call.args == {} and default_call.timeout is None
    assert default_call.replica is None
    exact = parser.parse_args(["invoke", "readings", "current", "--replica", "a"])
    assert exact.replica == "a"


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "soon"])
def test_invoke_rejects_a_timeout_that_is_not_positive(value, capsys):
    parser = ArgumentParser.create_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["invoke", "readings", "current", "--timeout", value])

    assert "--timeout" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["[1]", "not json", '"text"', "3"])
def test_invoke_rejects_arguments_that_are_not_a_json_object(value, capsys):
    parser = ArgumentParser.create_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["invoke", "readings", "current", "--args", value])

    assert "--args" in capsys.readouterr().err


def test_capabilities_table_lists_every_capability(serving_sensors, capfd):
    output = _cli("capabilities", "--socket", CAPABILITY_ADDRESS, capfd=capfd)

    header, *rows = output.splitlines()
    assert header.split() == [
        "SERVICE",
        "WORKLOAD",
        "READY",
        "CAPABILITY",
        "SIDE",
        "EFFECTS",
        "DESCRIPTION",
    ]
    assert [row.split()[:3] for row in rows] == [["readings", "sensors", "1/1"]] * 2
    assert "Current readings by zone." in output
    assert "Reset the counters." in output


def test_capabilities_of_one_service_shows_its_replicas(serving_sensors, capfd):
    output = _cli(
        "capabilities", "readings", "--socket", CAPABILITY_ADDRESS, capfd=capfd
    )

    replicas = output.split("\n\n")[1].splitlines()
    assert [line.split() for line in replicas] == [
        ["REPLICA", "STATE", "READY", "BUSY"],
        ["sensors", "running", "yes", "no"],
    ]


def test_capabilities_names_what_has_no_service():
    entry = {"name": "empty", "workload": "gone", "replicas": [], "capabilities": []}
    data = {"services": [entry], "without_service": ["valve", "pump"]}

    lines = OutputFormatter._format_capabilities(data).splitlines()

    assert lines[1].split() == ["empty", "gone", "0/0", "-", "-", "-"]
    assert lines[-1] == "Without a Service, so they cannot be called: valve, pump"
    nothing = OutputFormatter._format_capabilities(
        {"services": [], "without_service": []}
    )
    assert nothing == "No Services"


def test_capabilities_json_is_filtered_by_service(serving_sensors, capfd):
    output = _cli(
        "capabilities", "readings", "--socket", CAPABILITY_ADDRESS,
        "--format", "json", capfd=capfd,
    )  # fmt: skip

    (entry,) = json.loads(output)["services"]
    assert entry["name"] == "readings"
    assert {spec["name"] for spec in entry["capabilities"]} == {"current", "reset"}


def test_capabilities_of_an_unknown_service_is_reported_as_an_error(
    serving_sensors, capfd
):
    output = _cli("capabilities", "ghost", "--socket", CAPABILITY_ADDRESS, capfd=capfd)

    assert output.strip() == "Error: Unknown Service 'ghost'"


def test_invoke_an_exact_replica(serving_sensors, sent, capfd):
    output = _cli(
        "invoke", "readings", "current", "--replica", "sensors", "--format", "json",
        "--socket", CAPABILITY_ADDRESS, capfd=capfd,
    )  # fmt: skip

    assert json.loads(output)["replica"] == "sensors"
    assert sent[-1][1] == ["readings", "current", {}, None, "sensors"]
    refused = _cli(
        "invoke", "readings", "current", "--replica", "ghost",
        "--socket", CAPABILITY_ADDRESS, capfd=capfd,
    )  # fmt: skip
    assert refused.strip() == "Error: Service 'readings' has no replica 'ghost'"


def test_invoke_prints_the_result_as_indented_json(serving_sensors, capfd):
    output = _cli(
        "invoke", "readings", "current", "--args", '{"zone": "B"}',
        "--socket", CAPABILITY_ADDRESS, capfd=capfd,
    )  # fmt: skip

    assert json.loads(output) == {"zone": "B", "value": 41.0}
    assert output.startswith("{\n  ")


def test_invoke_without_arguments_uses_an_empty_object(serving_sensors, capfd):
    output = _cli(
        "invoke", "readings", "current", "--socket", CAPABILITY_ADDRESS, capfd=capfd
    )

    assert json.loads(output)["zone"] == "A"


def test_invoke_reports_why_a_side_effect_call_is_refused(locked_sensors, capfd):
    output = _cli(
        "invoke", "readings", "reset", "--socket", LOCKED_ADDRESS, capfd=capfd
    )

    assert output.startswith("Error: ")
    assert "has side effects" in output


def test_invoke_waits_for_the_capability_timeout_by_default(
    serving_sensors, sent, capfd
):
    output = _cli(
        "invoke", "readings", "current", "--socket", CAPABILITY_ADDRESS, capfd=capfd
    )

    assert json.loads(output)["zone"] == "A"
    # The timeout of `current` is 12 s: that long to wait for a replica, and that
    # long to run. No budget is sent, and the CLI waits 29 s.
    assert sent == [
        ("capabilities", ["readings"], None),
        ("invoke", ["readings", "current", {}], 24.0 + CLIConstants.INVOKE_MARGIN),
    ]


def test_invoke_timeout_is_sent_as_the_budget(serving_sensors, sent, capfd):
    output = _cli(
        "invoke", "readings", "current", "--timeout", "10",
        "--socket", CAPABILITY_ADDRESS, capfd=capfd,
    )  # fmt: skip

    assert "zone" in output
    assert sent[-1] == (
        "invoke",
        ["readings", "current", {}, 10.0],
        10.0 + CLIConstants.INVOKE_MARGIN,
    )


def test_invoke_with_no_answer_says_the_call_may_still_run(
    busy_sensors, monkeypatch, capfd
):
    # The CLI gives up before the orchestrator answers.
    monkeypatch.setattr(CLIConstants, "INVOKE_MARGIN", -0.8)

    output = _cli(
        "invoke", "readings", "wait", "--args", '{"seconds": 0.6}',
        "--timeout", "1", "--socket", BUSY_ADDRESS, capfd=capfd,
    )  # fmt: skip

    assert output.strip() == "No answer within 0.2 s; the call may still be running."


def test_invoke_without_an_orchestrator_cannot_connect(monkeypatch, capfd):
    real_request = cli_module.request

    def quick(*args, **kwargs):
        return real_request(*args, **{**kwargs, "timeout": 0.5})

    monkeypatch.setattr(cli_module, "request", quick)

    output = _cli(
        "invoke", "readings", "current", "--socket", UNREACHABLE_ADDRESS, capfd=capfd
    )

    assert output.startswith("Error: Cannot connect to ZMQ address")


def test_scale_cli_updates_workload(cli_response, orchestrator):
    args = ArgumentParser.create_parser().parse_args(["scale", "worker", "0"])
    ArgumentParser.prepare_command_from_args(args)
    response = cli_response(args.command[0], args.command[1:])
    assert response["data"]["desired_replicas"] == 0
    assert orchestrator.workload("worker").desired_replicas == 0


def test_run_job_cli_runs_an_ended_job_again(cli_response, orchestrator):
    from PyOrchestrate import AgentTemplate, JobSpec
    from test.test_workload_lifecycle import Finite, wait_for

    first = orchestrator.apply(JobSpec("report", AgentTemplate(Finite)))
    wait_for(lambda: orchestrator.workload("report").result is not None)
    args = ArgumentParser.create_parser().parse_args(["run-job", "report"])
    ArgumentParser.prepare_command_from_args(args)
    response = cli_response(args.command[0], args.command[1:])
    assert response["data"]["workload_id"] != str(first.workload_id)

    refused = cli_response("run_job", ["worker"])
    assert (refused["status"], refused["code"]) == ("error", 409)


def test_run_job_takes_the_options_of_cancel():
    parse = ArgumentParser.create_parser().parse_args
    options = ["report", "--socket", "tcp://127.0.0.1:1", "--format", "json"]
    run, cancel = (vars(parse([name, *options])) for name in ("run-job", "cancel"))
    assert {**run, "command": None} == {**cancel, "command": None}
