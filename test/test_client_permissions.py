"""What each client of the commands may do, from what the user wrote."""

import re

import pytest

from PyOrchestrate.core.permissions import (
    CHANGES,
    CLIENTS,
    ClientPermissions,
    CommandPermissions,
    client_of,
)

ALL = CommandPermissions.ALL_COMMANDS
LOOK = ALL - CHANGES
PRODUCTION = CommandPermissions.PRODUCTION
MONITORING = CommandPermissions.MONITORING


@pytest.mark.parametrize(
    "allowed, cli, console, mcp",
    [
        (None, ALL, LOOK, LOOK),
        ("development", ALL, LOOK, LOOK),
        ({"cli": "development"}, ALL, LOOK, LOOK),
        ("production", PRODUCTION, PRODUCTION, PRODUCTION),
        ("monitoring", MONITORING, MONITORING, MONITORING),
        ({"console": "development"}, ALL, ALL, LOOK),
        ({"cli": "production", "console": "development"}, PRODUCTION, ALL, PRODUCTION),
        ({"mcp": "Production"}, ALL, LOOK, PRODUCTION),
        (
            {"ps", "shutdown"},
            {"ps", "shutdown", "commands"},
            {"ps", "commands"},
            {"ps", "commands"},
        ),
        ({"mcp": {"run_job"}}, ALL, LOOK, {"run_job", "commands"}),
    ],
)
def test_each_client_has_its_commands(allowed, cli, console, mcp):
    permissions = ClientPermissions(allowed)
    assert [permissions.of(name) for name in CLIENTS] == [cli, console, mcp]


def test_who_is_not_named_can_still_read_the_logs():
    assert "logs" in ClientPermissions(None).of("console")


def test_every_command_is_known_to_change_something_or_not():
    # A new command fails here: decide, and add it to CHANGES or to this list.
    reading = {
        *("ps", "get_manifest", "status", "list_workloads", "workload_status"),
        *("stats", "history", "history-stats", "commands", "capabilities"),
        *("agent_classes", "connections", "reported_state", "logs", "invoke"),
    }
    assert CHANGES.isdisjoint(reading)
    assert CHANGES | reading == ALL


@pytest.mark.parametrize(
    "allowed, client, label",
    [
        (None, "cli", "all"),
        (None, "console", "custom"),
        ("Development", "cli", "development"),
        ("production", "mcp", "production"),
        ({"console": "development"}, "console", "development"),
        ({"ps"}, "cli", "custom"),
    ],
)
def test_the_label_of_a_client(allowed, client, label):
    assert ClientPermissions(allowed).label(client) == label


@pytest.mark.parametrize(
    "allowed, said",
    [
        (
            {"consol": "production"},
            "unknown clients in allowed_commands: 'consol'. "
            "The clients are cli, console and mcp",
        ),
        ({}, "allowed_commands names no client"),
        (
            {"mcp": None},
            "allowed_commands['mcp'] must be a preset name or a set of commands, "
            "not NoneType",
        ),
        (
            {"mcp": ["ps"]},
            "allowed_commands['mcp'] must be a preset name or a set of commands, "
            "not list",
        ),
        ({"mcp": {"histroy"}}, "unknown commands in allowed_commands: 'histroy'"),
        ({"mcp": "everything"}, "Unknown preset 'everything'"),
        (
            ["ps"],
            "allowed_commands must be a preset name, a set of commands or a "
            "dictionary by client, not list",
        ),
    ],
)
def test_what_is_not_a_permission_is_refused(allowed, said):
    with pytest.raises(ValueError, match=re.escape(said)):
        ClientPermissions(allowed)


def test_changing_what_was_given_changes_no_permission():
    allowed = {"mcp": {"ps"}}
    permissions = ClientPermissions(allowed)
    allowed["mcp"].add("shutdown")
    assert "shutdown" not in permissions.of("mcp")


@pytest.mark.parametrize(
    "sender, client",
    [
        ("cli", "cli"),
        ("web_interface", "console"),
        ("mcp_server", "mcp"),
        ("my-script", "cli"),
        ("console", "cli"),
        ({}, "cli"),
        (5, "cli"),
    ],
)
def test_the_client_a_sender_stands_for(sender, client):
    assert client_of(sender) == client


def test_some_client_has_a_command():
    permissions = ClientPermissions({"cli": "monitoring", "mcp": {"logs"}})
    assert permissions.some_client_has("logs")
    assert not ClientPermissions("production").some_client_has("logs")
