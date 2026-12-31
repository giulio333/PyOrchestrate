"""The logs over HTTP: what the page of the console reads, over real orchestrators."""

import sys
from tempfile import TemporaryDirectory

import pytest

from PyOrchestrate import Orchestrator
from PyOrchestrate.core.logs.line import LogSource
from PyOrchestrate.core.utilities.command_handler import CommandPermissions
from PyOrchestrate.web_interface import server
from test.submitting import TEMPORARY, socket_address
from test.test_agent_classes_command import running, send
from test.test_logs_command import REPORT, add
from test.test_web_console import web

NOT_ALLOWED = (
    "The orchestrator does not allow logs: add it to its command permissions, or use "
    "the development preset. Lines are collected from the next start on."
)
NO_LOGS = (
    "The orchestrator is of an earlier version, which has no logs command: update it."
)
ODD = LogSource("a/b&c", "a/b&c", "3" * 32, 1)


@pytest.fixture(scope="module")
def quiet():
    """An orchestrator without agents, for the requests that change nothing."""
    with running() as engine:
        add(engine, "Read 1")
        add(engine, "late", level="WARNING", level_no=30)
        add(engine, "failed", REPORT, level="ERROR", level_no=40)
        add(engine, "100% <b> & more", ODD)
        yield engine


@pytest.fixture(scope="module")
def client(quiet):
    with web(quiet.config.command_zmq_address) as found:
        yield found


def test_logs_are_the_answer_of_the_command(quiet, client):
    response = client.get("/api/logs")
    expected = send(quiet, "logs")

    assert response.status_code == 200, response.text
    found = response.json()
    assert found.pop("now") <= expected.pop("now")
    assert found == expected
    assert len(found["lines"]) == 4


@pytest.mark.parametrize(
    "filters, found",
    [
        ({"workload": "read"}, ["Read 1", "late"]),
        ({"agent": "report"}, ["failed"]),
        ({"agent": "a/b&c"}, ["100% <b> & more"]),
        ({"min_level": "WARNING"}, ["late", "failed"]),
        ({"text": "100% <B> &"}, ["100% <b> & more"]),
        ({"limit": 1}, ["100% <b> & more"]),
        ({"after_seq": 2}, ["failed", "100% <b> & more"]),
    ],
)
def test_filters_reach_the_command(client, filters, found):
    response = client.get("/api/logs", params=filters)

    assert response.status_code == 200, response.text
    assert [line["message"] for line in response.json()["lines"]] == found


def test_the_count_of_the_reading_before_reaches_the_command(client):
    # Four lines came in all, and two of them after the second.
    params = {"after_seq": 2, "after_count": 1}
    assert client.get("/api/logs", params=params).json()["skipped"] == 1
    params = {"after_seq": 2, "after_count": 2}
    assert client.get("/api/logs", params=params).json()["skipped"] == 0


# Without `commands` it cannot tell a refusal from a command it does not have.
@pytest.mark.parametrize("allowed", [{"commands", "ps"}, {"ps"}, "production"])
def test_logs_not_allowed(allowed):
    with running(allowed_commands=allowed) as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/logs")

    assert response.status_code == 403
    assert response.json() == {"detail": NOT_ALLOWED}


def test_logs_of_an_earlier_orchestrator(monkeypatch):
    earlier = CommandPermissions.ALL_COMMANDS - {"logs"}
    monkeypatch.setattr(CommandPermissions, "ALL_COMMANDS", earlier)
    with running() as engine:
        with web(engine.config.command_zmq_address) as client:
            response = client.get("/api/logs")

    assert response.status_code == 501
    assert response.json() == {"detail": NO_LOGS}


def test_an_orchestrator_that_collects_nothing_says_why():
    """Not as one that does not answer: a 503 would hide the reason."""
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        address = socket_address(directory)
        engine = Orchestrator(Orchestrator.Config(command_zmq_address=address))
        try:
            with web(address) as client:
                response = client.get("/api/logs")
        finally:
            engine.shutdown()

    assert response.status_code == 409
    assert response.json() == {"detail": "The orchestrator has not started yet"}


def test_no_answer_is_a_503(monkeypatch):
    patience = server.OrchestratorClient.send_command
    monkeypatch.setattr(
        server.OrchestratorClient,
        "send_command",
        lambda self, command, args=None: patience(self, command, args, timeout=0.2),
    )
    with web(socket_address(TEMPORARY, "pyo-nobody")) as client:
        response = client.get("/api/logs")

    assert response.status_code == 503
    assert "Cannot connect to orchestrator" in response.json()["detail"]


@pytest.mark.parametrize(
    "filters, status, said",
    [
        ({"min_level": "LOUD"}, 400, "LOUD"),
        ({"limit": 0}, 400, "limit must be an integer of at least 1"),
        ({"after_seq": "x"}, 422, "after_seq"),
    ],
)
def test_a_filter_that_makes_no_sense(client, filters, status, said):
    response = client.get("/api/logs", params=filters)

    assert response.status_code == status
    assert said in str(response.json()["detail"])


def test_logs_need_the_token(quiet):
    address = quiet.config.command_zmq_address
    with web(address, enable_auth=True, auth_token="secret") as client:
        anonymous = client.get("/api/logs")
        known = client.get("/api/logs", headers={"Authorization": "Bearer secret"})

    assert anonymous.status_code == 401
    assert known.status_code == 200, known.text


TOKEN = ["--enable-auth", "--auth-token", "secret"]


@pytest.mark.parametrize(
    "arguments, warns",
    [
        (["--host", "0.0.0.0"], True),
        (["--host", "::"], True),
        (["--host", "192.168.1.4"], True),
        (["--host", "0.0.0.0", *TOKEN], False),
        ([], False),
        (["--host", "localhost"], False),
        (["--host", "::1"], False),
    ],
)
def test_the_server_warns_when_others_can_read(monkeypatch, capsys, arguments, warns):
    monkeypatch.setattr(server.PyOrchestrateWebServer, "run", lambda self: None)
    monkeypatch.setattr(sys, "argv", ["pyorchestrate-web", *arguments])

    server.main()

    said = capsys.readouterr().out
    assert ("what the agents write" in said) is warns
    assert ("--enable-auth" in said) is warns
    assert "change" not in said


def test_the_warning_tells_that_others_can_change_things_too(monkeypatch, capsys):
    monkeypatch.setattr(server.PyOrchestrateWebServer, "run", lambda self: None)
    arguments = ["--host", "0.0.0.0", "--allow-control"]
    monkeypatch.setattr(sys, "argv", ["pyorchestrate-web", *arguments])

    server.main()

    said = capsys.readouterr().out
    assert "change its workloads and configuration" in said
