"""What each client of the command interface may do.

A client is told from the others by the name its requests carry, which its own code
writes: this protects from mistakes, not from an attack.
"""

from collections.abc import Mapping
from typing import TypeAlias

CLIENTS: tuple[str, ...] = ("cli", "console", "mcp")
"""The clients that can be named, the scripts of the user counting as ``cli``."""

CHANGES: frozenset[str] = frozenset(
    {
        *("scale_workload", "cancel_job", "run_job", "apply_manifest", "shutdown"),
        "invoke-control",
    }
)
"""The commands that change something: a console or an MCP server has them only when
it is named."""

ClientValue: TypeAlias = set[str] | str
"""What one client may do: a set of commands, or the name of a preset."""

AllowedCommands: TypeAlias = ClientValue | Mapping[str, ClientValue] | None
"""What ``allowed_commands`` takes: a value, one for each client, or None for all."""

_SENDERS = (("web_interface", "console"), ("mcp_server", "mcp"))


def client_of(sender: object) -> str:
    """Return the client that the sender of a request stands for.

    Args:
        sender: What the request says, which can be anything.
    """
    return next((client for name, client in _SENDERS if sender == name), "cli")


class CommandPermissions:
    """
    Command permissions management for PyOrchestrate CLI interface.

    Provides predefined permission sets for different environments and
    utilities for command filtering.
    """

    # All available commands
    ALL_COMMANDS = {
        "ps",
        "scale_workload",
        "cancel_job",
        "run_job",
        "apply_manifest",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "shutdown",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        # In no other preset: what agents write may be confidential.
        "logs",
        "invoke",
        # A permission, not a command: it lets `invoke` call capabilities that
        # declare side effects. `execute_command` never runs it by itself.
        "invoke-control",
    }

    # Predefined permission sets
    PRODUCTION = {
        "ps",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        "invoke",
    }

    DEVELOPMENT = ALL_COMMANDS.copy()

    READ_ONLY = {
        "ps",
        "get_manifest",
        "status",
        "list_workloads",
        "workload_status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
        "invoke",
    }

    MONITORING = {
        "list_workloads",
        "workload_status",
        "ps",
        "get_manifest",
        "status",
        "stats",
        "history",
        "history-stats",
        "commands",
        "capabilities",
        "agent_classes",
        "connections",
        "reported_state",
    }

    @classmethod
    def validate_commands(cls, commands: set[str]) -> set[str]:
        """
        Refuse unknown commands.

        Args:
            commands: Set of command names to validate

        Returns:
            A copy of the set

        Raises:
            ValueError: If some names are not commands, with a list of them
        """
        unknown = commands - cls.ALL_COMMANDS
        if unknown:
            names = ", ".join(sorted(map(repr, unknown)))
            raise ValueError(f"unknown commands in allowed_commands: {names}")
        return commands.copy()

    @classmethod
    def get_preset(cls, preset_name: str) -> set[str]:
        """
        Get a predefined permission set.

        Args:
            preset_name: Name of the preset (production, development, read_only, monitoring)

        Returns:
            Set of allowed commands

        Raises:
            ValueError: If preset_name is not recognized
        """
        presets = {
            "production": cls.PRODUCTION,
            "development": cls.DEVELOPMENT,
            "read_only": cls.READ_ONLY,
            "monitoring": cls.MONITORING,
        }

        if preset_name.lower() not in presets:
            available = ", ".join(presets.keys())
            raise ValueError(
                f"Unknown preset '{preset_name}'. Available presets: {available}"
            )

        return presets[preset_name.lower()].copy()


def _check(value: object, where: str) -> tuple[frozenset[str], str]:
    """Return the commands of a value, and its name.

    Raises:
        ValueError: The value is not a preset or a set of commands.
    """
    if isinstance(value, str):
        return frozenset(CommandPermissions.get_preset(value)), value.lower()
    if isinstance(value, set):
        return frozenset(CommandPermissions.validate_commands(value)), "custom"
    raise ValueError(
        f"{where} must be a preset name or a set of commands, "
        f"not {type(value).__name__}"
    )


class ClientPermissions:
    """The commands of each client, from the value of ``allowed_commands``.

    A client that is named has its value. Without one, ``cli`` has every command, and
    the others have what ``cli`` has without what changes something. A value that is
    not by client is the one of ``cli``. ``commands`` is always there: with it a client
    asks what it may do.
    """

    def __init__(self, allowed: AllowedCommands = None) -> None:
        """Read the permissions.

        Args:
            allowed: The value of ``allowed_commands``.

        Raises:
            ValueError: A client, a preset or a command does not exist, or the value
                is of another type.
        """
        named = self._named(allowed)
        everything = (frozenset(CommandPermissions.ALL_COMMANDS), "all")
        base, label = named.get("cli", everything)
        looking = base - CHANGES
        others = (looking, label if looking == base else "custom")
        found = {"cli": (base, label), "console": others, "mcp": others, **named}
        self._commands = {
            client: commands | {"commands"} for client, (commands, _) in found.items()
        }
        self._labels = {client: label for client, (_, label) in found.items()}

    @staticmethod
    def _named(allowed: object) -> dict[str, tuple[frozenset[str], str]]:
        if allowed is None:
            return {}
        if isinstance(allowed, (str, set)):
            return {"cli": _check(allowed, "allowed_commands")}
        if not isinstance(allowed, Mapping):
            raise ValueError(
                "allowed_commands must be a preset name, a set of commands or a "
                f"dictionary by client, not {type(allowed).__name__}"
            )
        if not allowed:
            raise ValueError("allowed_commands names no client")
        if unknown := [name for name in allowed if name not in CLIENTS]:
            names = ", ".join(sorted(map(repr, unknown)))
            raise ValueError(
                f"unknown clients in allowed_commands: {names}. "
                "The clients are cli, console and mcp"
            )
        return {
            client: _check(value, f"allowed_commands[{client!r}]")
            for client, value in allowed.items()
        }

    def of(self, client: str) -> frozenset[str]:
        """Return the commands of a client, one of ``CLIENTS``."""
        return self._commands[client]

    def label(self, client: str) -> str:
        """Return ``all``, the name of the preset of a client, or ``custom``."""
        return self._labels[client]

    def some_client_has(self, command: str) -> bool:
        """Tell whether a command is allowed to at least one client."""
        return any(command in commands for commands in self._commands.values())
