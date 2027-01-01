"""What the web console asks first, over a real orchestrator."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
from tempfile import TemporaryDirectory
import time

from fastapi.testclient import TestClient
import pytest

from PyOrchestrate import (
    AgentTemplate,
    DeploymentSpec,
    JobSpec,
    Orchestrator,
    __version__,
)
from PyOrchestrate.agent import BaseThreadAgent
from PyOrchestrate.core.permissions import AllowedCommands
from PyOrchestrate.core.utilities import command_handler
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandPermissions,
)
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.submitting import TEMPORARY, socket_address
from test.test_rollout import Server
from test.test_workload_commands import send
from test.test_workload_lifecycle import Finite, wait_for

NO_CONTROL = "Start pyorchestrate-web with --allow-control to change anything."
NOT_ALLOWED = (
    "The orchestrator does not allow the console to scale, cancel and run: name "
    "'console' in its allowed_commands, for instance with the development preset."
)
NOT_TOLD = (
    "The orchestrator does not say what it allows: add commands to its command "
    "permissions."
)

CLASSES_NOT_ALLOWED = (
    "The orchestrator does not allow agent_classes: add it to its command permissions."
)
NO_CLASSES = (
    "The orchestrator is of an earlier version, which has no agent_classes command: "
    "update it."
)


@contextmanager
def running(allowed_commands: AllowedCommands = None) -> Iterator[Orchestrator]:
    """A started engine that accepts the given commands."""
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                command_zmq_address=socket_address(directory),
                allowed_commands=allowed_commands,
            )
        )
        orchestrator.start()
        try:
            yield orchestrator
        finally:
            orchestrator.shutdown()


def web(address: str, **config) -> TestClient:
    app = create_app(WebServerConfig(socket_path=address, **config))
    return TestClient(app, base_url="http://localhost")


@pytest.mark.parametrize(
    "allow_control, allowed, can, reason",
    [
        (False, None, set(), NO_CONTROL),
        # Without its name the console can only look, whatever the CLI may do.
        (True, None, set(), NOT_ALLOWED),
        (True, "development", {"scale", "cancel", "run"}, None),
        (True, "production", set(), NOT_ALLOWED),
        (True, {"scale_workload"}, {"scale"}, None),
        (True, {"cancel_job"}, {"cancel"}, None),
        (True, {"run_job"}, {"run"}, None),
        (True, {"status"}, set(), NOT_ALLOWED),
        (False, "production", set(), NO_CONTROL),
        (False, {"status"}, set(), NO_CONTROL),
    ],
)
def test_console_says_what_can_be_done(allow_control, allowed, can, reason):
    with running(None if allowed is None else {"console": allowed}) as orchestrator:
        address = orchestrator.config.command_zmq_address
        with web(address, allow_control=allow_control) as client:
            response = client.get("/api/console")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "version": __version__,
        "orchestrator_version": __version__,
        "socket": address,
        "can_scale": "scale" in can,
        "can_cancel": "cancel" in can,
        "can_run": "run" in can,
        "can_invoke": allow_control and allowed in (None, "development", "production"),
        "can_invoke_side_effects": allow_control and allowed == "development",
        "read_only": reason,
    }


def test_console_tells_the_version_of_the_orchestrator(monkeypatch):
    """The two can run from different installations."""
    monkeypatch.setattr(command_handler, "__version__", "9.9.9")
    with running() as orchestrator:
        with web(orchestrator.config.command_zmq_address) as client:
            answer = client.get("/api/console").json()

    assert (answer["version"], answer["orchestrator_version"]) == (__version__, "9.9.9")


def test_console_needs_the_token_when_there_is_one():
    with running() as orchestrator:
        with web(
            orchestrator.config.command_zmq_address,
            enable_auth=True,
            auth_token="secret",
        ) as client:
            anonymous = client.get("/api/console")
            wrong = client.get(
                "/api/console", headers={"Authorization": "Bearer wrong"}
            )
            known = client.get(
                "/api/console", headers={"Authorization": "Bearer secret"}
            )

    assert (anonymous.status_code, wrong.status_code) == (401, 401)
    assert known.status_code == 200, known.text


@pytest.mark.slow
def test_console_reports_a_missing_orchestrator():
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        address = socket_address(directory, "nobody")
        with web(address) as client:
            response = client.get("/api/console")

    assert response.status_code == 503
    assert response.json()["detail"] == f"Cannot connect to orchestrator at {address}"


def test_an_earlier_orchestrator_may_refuse_commands(monkeypatch):
    """Today `commands` is always allowed: one that refuses it is of another version."""

    def refuse(client):
        raise CommandException("Command 'commands' is not allowed", 403)

    with running({"console": "development"}) as orchestrator:
        handler = orchestrator.command_interface.command_handler
        monkeypatch.setattr(handler, "_cmd_allowed_commands", refuse)
        address = orchestrator.config.command_zmq_address
        with web(address, allow_control=True) as client:
            answer = client.get("/api/console").json()

    assert (answer["read_only"], answer["can_scale"]) == (NOT_TOLD, False)
    assert answer["orchestrator_version"] is None


def test_console_passes_on_a_failure_of_commands(monkeypatch):
    """Only a refusal means "read only": anything else is an error."""

    def fail(client):
        raise CommandException("The list is broken", 500)

    with running() as orchestrator:
        handler = orchestrator.command_interface.command_handler
        monkeypatch.setattr(handler, "_cmd_allowed_commands", fail)
        with web(orchestrator.config.command_zmq_address) as client:
            response = client.get("/api/console")

    assert response.status_code == 500
    assert response.json() == {"detail": "The list is broken"}


def test_history_carries_instance_and_clock():
    with running() as engine:
        engine.apply(JobSpec("once", AgentTemplate(Finite)))
        wait_for(lambda: engine.workload("once").result is not None)

        before = time.time()
        data = send(engine, "history")

        assert data["instance"] == engine.instance_id
        assert before <= data["now"] <= time.time()
        assert data["now"] >= data["events"][-1]["t_wall"]


def test_agent_classes_are_the_answer_of_the_command():
    with running() as engine:
        engine.apply(DeploymentSpec("api", AgentTemplate(Server), 1))
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/agent-classes")
        # Through JSON, as over the wire: a tuple becomes a list.
        expected = json.loads(json.dumps(send(engine, "agent_classes")))

    assert response.status_code == 200, response.text
    assert response.json() == expected
    assert [item["name"] for item in expected["classes"]] == ["Server"]


# Without `commands` it cannot tell a refusal from a command it does not have.
@pytest.mark.parametrize("allowed", [{"commands", "ps"}, {"ps"}])
def test_agent_classes_not_allowed(allowed):
    with running(allowed) as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/agent-classes")

    assert response.status_code == 403
    assert response.json() == {"detail": CLASSES_NOT_ALLOWED}


def test_agent_classes_of_an_earlier_orchestrator(monkeypatch):
    earlier = CommandPermissions.ALL_COMMANDS - {"agent_classes"}
    monkeypatch.setattr(CommandPermissions, "ALL_COMMANDS", earlier)
    with running() as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/agent-classes")

    assert response.status_code == 501
    assert response.json() == {"detail": NO_CLASSES}


def test_agent_classes_need_the_token():
    with running() as engine:
        address = engine.config.command_zmq_address
        with web(address, enable_auth=True, auth_token="secret") as client:
            anonymous = client.get("/api/agent-classes")
            known = client.get(
                "/api/agent-classes", headers={"Authorization": "Bearer secret"}
            )

    assert anonymous.status_code == 401
    assert known.status_code == 200, known.text


def test_connections_are_the_answer_of_the_command():
    with running() as engine:
        engine.apply(DeploymentSpec("api", AgentTemplate(Server), 1))
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/connections")
        expected = json.loads(json.dumps(send(engine, "connections")))

    assert response.status_code == 200, response.text
    data = response.json()
    # The console is a client too, and each reading has its time.
    assert [item["name"] for item in data.pop("clients")] == ["web_interface"]
    assert data.pop("now") <= expected.pop("now")
    del expected["clients"]
    assert data == expected
    assert [item["name"] for item in data["workloads"]] == ["api"]


# Without `commands` it cannot tell a refusal from a command it does not have.
@pytest.mark.parametrize("allowed", [{"commands", "ps"}, {"ps"}])
def test_connections_not_allowed(allowed):
    with running(allowed) as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/connections")

    assert response.status_code == 403
    assert response.json() == {
        "detail": "The orchestrator does not allow connections: add it to its "
        "command permissions."
    }


def test_connections_of_an_earlier_orchestrator(monkeypatch):
    earlier = CommandPermissions.ALL_COMMANDS - {"connections"}
    monkeypatch.setattr(CommandPermissions, "ALL_COMMANDS", earlier)
    with running() as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/connections")

    assert response.status_code == 501
    assert "which has no connections command" in response.json()["detail"]


def test_connections_need_the_token():
    with running() as engine:
        address = engine.config.command_zmq_address
        with web(address, enable_auth=True, auth_token="secret") as client:
            anonymous = client.get("/api/connections")
            known = client.get(
                "/api/connections", headers={"Authorization": "Bearer secret"}
            )

    assert anonymous.status_code == 401
    assert known.status_code == 200, known.text


@dataclass(frozen=True)
class QueueState:
    pending: int


class Reporter(BaseThreadAgent):
    def execute(self):
        super().execute()
        self.report_state(QueueState(3))
        self.control_events.stop_event.wait(30)


def test_the_reported_state_is_the_answer_of_the_command():
    with running() as engine:
        for name in ("one", "two"):
            engine.apply(DeploymentSpec(name, AgentTemplate(Reporter), 1))
        wait_for(lambda: len(engine.reported_state()) == 2)
        with web(engine.config.command_zmq_address) as client:
            every = client.get("/api/reported-state")
            one = client.get("/api/reported-state", params={"workload": "one"})
            other = client.get("/api/reported-state", params={"workload": "other"})
        expected = send(engine, "reported_state")

    assert every.status_code == 200, every.text
    assert every.json() == expected
    assert [item["workload"] for item in one.json()["replicas"]] == ["one"]
    assert other.status_code == 404


# Without `commands` it cannot tell a refusal from a command it does not have.
@pytest.mark.parametrize("allowed", [{"commands", "ps"}, {"ps"}])
def test_the_reported_state_not_allowed(allowed):
    with running(allowed) as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/reported-state")

    assert response.status_code == 403
    assert response.json() == {
        "detail": "The orchestrator does not allow reported_state: add it to its "
        "command permissions."
    }


def test_the_reported_state_of_an_earlier_orchestrator(monkeypatch):
    earlier = CommandPermissions.ALL_COMMANDS - {"reported_state"}
    monkeypatch.setattr(CommandPermissions, "ALL_COMMANDS", earlier)
    with running() as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/reported-state")

    assert response.status_code == 501
    assert "which has no reported_state command" in response.json()["detail"]


def test_the_reported_state_needs_the_token():
    with running() as engine:
        address = engine.config.command_zmq_address
        with web(address, enable_auth=True, auth_token="secret") as client:
            assert client.get("/api/reported-state").status_code == 401
