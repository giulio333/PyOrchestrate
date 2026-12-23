"""What the web console asks first, over a real orchestrator."""

from collections.abc import Iterator
from contextlib import contextmanager
from tempfile import TemporaryDirectory
import time

from fastapi.testclient import TestClient
import pytest

from PyOrchestrate import AgentTemplate, JobSpec, Orchestrator, __version__
from PyOrchestrate.core.utilities.command_handler import CommandException
from PyOrchestrate.web_interface.server import WebServerConfig, create_app
from test.test_workload_commands import send
from test.test_workload_lifecycle import Finite, wait_for

NO_CONTROL = "Start pyorchestrate-web with --allow-control to change anything."
NOT_ALLOWED = (
    "The orchestrator does not allow scale and cancel: add scale_workload and "
    "cancel_job to its command permissions, or use the development preset."
)
NOT_TOLD = (
    "The orchestrator does not say what it allows: add commands to its command "
    "permissions."
)


@contextmanager
def running(allowed_commands: set[str] | str | None = None) -> Iterator[Orchestrator]:
    """A started engine that accepts the given commands."""
    with TemporaryDirectory(prefix="pyo-", dir="/tmp") as directory:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                command_zmq_address=f"ipc://{directory}/command",
                allowed_commands=allowed_commands,
            )
        )
        orchestrator.start()
        try:
            yield orchestrator
        finally:
            orchestrator.shutdown()


def web(address: str, **config) -> TestClient:
    return TestClient(create_app(WebServerConfig(socket_path=address, **config)))


@pytest.mark.parametrize(
    "allow_control, allowed, scale, cancel, reason",
    [
        (False, None, False, False, NO_CONTROL),
        (True, None, True, True, None),
        (True, "production", False, False, NOT_ALLOWED),
        (True, {"commands", "scale_workload"}, True, False, None),
        (True, {"commands", "cancel_job"}, False, True, None),
        (True, {"commands", "status"}, False, False, NOT_ALLOWED),
        # Without `commands` there is no telling what else is allowed.
        (True, {"status", "scale_workload"}, False, False, NOT_TOLD),
        (True, {"status", "list_workloads", "scale_workload"}, False, False, NOT_TOLD),
        (False, "production", False, False, NO_CONTROL),
        (False, {"status"}, False, False, NO_CONTROL),
    ],
)
def test_console_says_what_can_be_done(allow_control, allowed, scale, cancel, reason):
    with running(allowed) as orchestrator:
        address = orchestrator.config.command_zmq_address
        with web(address, allow_control=allow_control) as client:
            response = client.get("/api/console")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "version": __version__,
        "socket": address,
        "can_scale": scale,
        "can_cancel": cancel,
        "read_only": reason,
    }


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


def test_console_reports_a_missing_orchestrator():
    with TemporaryDirectory(prefix="pyo-", dir="/tmp") as directory:
        address = f"ipc://{directory}/nobody"
        with web(address) as client:
            response = client.get("/api/console")

    assert response.status_code == 503
    assert response.json()["detail"] == f"Cannot connect to orchestrator at {address}"


def test_console_passes_on_a_failure_of_commands(monkeypatch):
    """Only a refusal means "read only": anything else is an error."""

    def fail():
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
