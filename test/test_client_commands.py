"""Each client of a running orchestrator has its own commands."""

from typing import Any

import pytest
import zmq

from PyOrchestrate import Orchestrator
from PyOrchestrate.client import request
from PyOrchestrate.core.permissions import CHANGES
from PyOrchestrate.core.utilities.messaging import CommandConnection, ServiceMessage
from test.test_capability_commands import serving
from test.test_web_console import running

CLI, CONSOLE, MCP = "cli", "web_interface", "mcp_server"


def ask(engine: Orchestrator, sender: str, command: str, args: list | None = None):
    address = engine.config.command_zmq_address
    return request(address, command, args, sender=sender, timeout=5)


def send_raw(engine: Orchestrator, sender: Any, command: str) -> dict:
    """Send a request written by hand: `request` takes only a string."""
    connection = CommandConnection(engine.config.command_zmq_address)
    try:
        message = ServiceMessage.create_command(sender, command)
        answer = connection.send_and_receive(message, 5)
    finally:
        connection.close()
    assert answer is not None
    return answer.payload


def test_a_refusal_says_who_and_where_to_change_it():
    with running({"cli": "development", "mcp": "production"}) as engine:
        answer = ask(engine, CONSOLE, "scale_workload", ["app", 1])
    assert answer["code"] == 403
    assert answer["error"] == (
        "Command 'scale_workload' is not allowed for the console. "
        "Name 'console' in allowed_commands to change it."
    )


@pytest.mark.parametrize(
    "sender, name, key",
    [
        (CLI, "the CLI", "cli"),
        ("my-script", "the CLI", "cli"),
        (MCP, "the MCP server", "mcp"),
    ],
)
def test_a_refusal_names_each_client(sender, name, key):
    with running({"cli": "production", "mcp": "production"}) as engine:
        error = ask(engine, sender, "shutdown")["error"]
    assert f"is not allowed for {name}. Name '{key}' in" in error


def test_commands_answers_for_the_client_that_asks():
    with running() as engine:
        cli, console = (ask(engine, who, "commands")["data"] for who in (CLI, CONSOLE))
    assert (cli["client"], console["client"]) == ("cli", "console")
    assert cli["restrictions_active"] is False
    assert console["restrictions_active"] is True
    assert set(console["restricted_commands"]) == CHANGES
    assert cli["clients"] == console["clients"]
    assert list(cli["clients"]) == ["cli", "console", "mcp"]
    assert console["clients"]["console"] == console["allowed_commands"]


def test_commands_is_allowed_to_everybody():
    with running({"cli": {"ps"}, "console": {"ps"}}) as engine:
        for sender in (CLI, CONSOLE, MCP):
            assert ask(engine, sender, "commands")["status"] == "success"


def test_status_names_the_permissions_of_the_client_that_asks():
    with running({"cli": "development", "mcp": "monitoring"}) as engine:
        labels = [
            ask(engine, sender, "status")["data"]["allowed"]
            for sender in (CLI, CONSOLE, MCP)
        ]
    assert labels == ["development", "custom", "monitoring"]


def test_side_effects_are_of_the_client_that_calls():
    with serving({"mcp": "development"}) as (engine, _):
        call = ["taps", "open", {"zone": "A"}]
        assert ask(engine, MCP, "invoke", call)["status"] == "success"
        refused = ask(engine, CONSOLE, "invoke", call)
    assert refused["code"] == 403
    assert "side effects" in refused["error"]


def test_the_manifest_is_writable_only_for_who_may_apply_it():
    with running({"console": "production"}) as engine:
        told = [
            ask(engine, sender, "get_manifest")["data"]["writable"]
            for sender in (CLI, CONSOLE)
        ]
    assert told == [True, False]


@pytest.mark.parametrize("sender", [{}, 5, None])
def test_a_sender_that_is_not_a_name_counts_as_the_cli(sender):
    with running("production") as engine:
        assert send_raw(engine, sender, "ps")["status"] == "success"
        refused = send_raw(engine, sender, "shutdown")
    assert refused["code"] == 403
    assert "for the CLI" in refused["error"]


def test_logs_are_collected_if_one_client_may_read_them():
    with running({"cli": "monitoring", "console": {"logs"}}) as engine:
        assert ask(engine, CONSOLE, "logs")["status"] == "success"
        assert ask(engine, CLI, "logs")["code"] == 403


def test_a_wrong_permission_is_refused_before_the_port_opens(address):
    config = Orchestrator.Config(
        command_zmq_address=address, allowed_commands={"web": "production"}
    )
    with pytest.raises(ValueError, match="unknown clients in allowed_commands"):
        Orchestrator(config)
    with zmq.Context() as context, context.socket(zmq.ROUTER) as probe:
        probe.bind(address)  # Nothing was left listening.
