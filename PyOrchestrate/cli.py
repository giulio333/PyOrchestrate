import argparse
import math
import os
import json
import time
import signal
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Any, Optional

from PyOrchestrate import __version__
from PyOrchestrate._cli_agents import (
    first_paragraph,
    format_class_card,
    format_class_list,
)
from PyOrchestrate.client import WORKLOAD_COMMANDS, OrchestratorUnavailable, request
from PyOrchestrate.manifest.yaml_loader import DEFAULT_AGENTS, DEFAULT_MANIFEST


class CLIConstants:
    """Constants used throughout the CLI application."""

    #: Alias of :data:`PyOrchestrate.__version__`, which reads the distribution
    #: metadata: the version is declared only in ``pyproject.toml``. Kept as an
    #: attribute so existing readers of ``CLIConstants.VERSION`` keep working.
    VERSION = __version__
    DEFAULT_ZMQ_ADDRESS = "tcp://127.0.0.1:5555"
    DEFAULT_STATS_INTERVAL = 2.0
    #: Seconds the CLI waits for the orchestrator to answer a command.
    COMMAND_TIMEOUT = 10.0
    #: Seconds ``invoke`` waits beyond the call's own limit (the capability's
    #: timeout, or ``--timeout``), so the orchestrator's 504 arrives first.
    INVOKE_MARGIN = 5.0
    #: Limit assumed for a capability whose timeout cannot be read: the default
    #: timeout of ``@capability``.
    DEFAULT_CAPABILITY_TIMEOUT = 30.0


class CommandClient:
    """Handles communication with the orchestrator via MessageChannel."""

    def __init__(self, zmq_address: str = CLIConstants.DEFAULT_ZMQ_ADDRESS):
        self.zmq_address = zmq_address

    def send_command(
        self,
        command: str,
        args: Optional[List[Any]] = None,
        *,
        timeout: float = CLIConstants.COMMAND_TIMEOUT,
    ) -> Optional[Dict[str, Any]]:
        """Send a command to the orchestrator and return the response.

        Returns:
            The response payload, or ``None`` when the orchestrator does not
            answer within ``timeout``.

        Args:
            command: Runtime command name.
            args: Optional command arguments.
            timeout: Seconds to wait for the answer. Defaults to
                :attr:`CLIConstants.COMMAND_TIMEOUT`.

        Raises:
            RuntimeError: The request could not be sent at all.
        """
        try:
            return request(
                self.zmq_address,
                command,
                args,
                sender="cli",
                timeout=timeout,
            )
        except OrchestratorUnavailable as e:
            if e.timed_out:
                return None
            raise RuntimeError(f"Communication error: {e.__cause__ or e}")


class BaseCommand(ABC):
    """Abstract base class for all CLI commands."""

    def __init__(self, client: CommandClient, formatter: "OutputFormatter"):
        self.client = client
        self.formatter = formatter

    @abstractmethod
    def execute(self, args: argparse.Namespace) -> None:
        """Execute the command with the given arguments."""
        pass


class OrchestratorCommand(BaseCommand):
    """Handles orchestrator management commands."""

    def execute(self, args: argparse.Namespace) -> None:
        """Execute orchestrator command."""
        try:
            command_args = args.command[1:]
            if args.command[0] == "invoke":
                self._invoke(args, command_args)
                return
            response = self.client.send_command(args.command[0], command_args)

            if response:
                self._print_response(args, response)
            else:
                self._print_unreachable()

        except RuntimeError as e:
            print(f"Error: {e}")

    def _invoke(self, args: argparse.Namespace, command_args: List[Any]) -> None:
        """Run ``invoke``, waiting as long as the call may take.

        The ``capabilities`` lookup that comes first tells an unreachable
        orchestrator from a call that is still running, and gives the
        capability's own timeout when no ``--timeout`` is set.
        """
        service, capability = command_args[0], command_args[1]
        lookup = self.client.send_command("capabilities", [service])
        if not lookup:
            self._print_unreachable()
            return

        budget, replica = getattr(args, "timeout", None), getattr(args, "replica", None)
        if budget is None:
            # That long to wait for a free replica, and that long to run.
            limit = 2 * self._capability_timeout(lookup, capability)
        else:
            limit = budget
        if replica is not None:
            command_args = [*command_args, budget, replica]
        elif budget is not None:
            command_args = [*command_args, budget]

        wait = limit + CLIConstants.INVOKE_MARGIN
        response = self.client.send_command("invoke", command_args, timeout=wait)
        if response:
            self._print_response(args, response)
        else:
            print(f"No answer within {wait:g} s; the call may still be running.")

    @staticmethod
    def _capability_timeout(lookup: Dict[str, Any], capability: str) -> float:
        """Read a capability's timeout from a ``capabilities`` answer.

        Falls back to the default timeout of a capability when the answer is
        an error or does not list it: ``invoke`` then reports why.
        """
        for entry in (lookup.get("data") or {}).get("services", []):
            for spec in entry.get("capabilities", []):
                if spec.get("name") == capability:
                    return float(spec["timeout"])
        return CLIConstants.DEFAULT_CAPABILITY_TIMEOUT

    def _print_response(
        self, args: argparse.Namespace, response: Dict[str, Any]
    ) -> None:
        """Print an answer of the orchestrator in the requested format."""
        output_format = getattr(args, "format", "table")
        command = args.command[0]
        if command == "agent_classes" and len(args.command) > 1:
            command = "agent_class"  # The answer has the same form.
        print(self.formatter.format_response(command, response, output_format))

    def _print_unreachable(self) -> None:
        """Report that the orchestrator did not answer."""
        print(
            f"Error: Cannot connect to ZMQ address {self.client.zmq_address}. "
            "Is the orchestrator running with command interface enabled?"
        )


class StatsCommand(BaseCommand):
    """Handles real-time stats monitoring."""

    def __init__(
        self,
        client: CommandClient,
        formatter: "OutputFormatter",
        interval: float = CLIConstants.DEFAULT_STATS_INTERVAL,
    ):
        super().__init__(client, formatter)
        self.interval = interval

    def execute(self, args: argparse.Namespace) -> None:
        """Display real-time stats of all agents."""
        self.interval = getattr(args, "interval", CLIConstants.DEFAULT_STATS_INTERVAL)

        def signal_handler(sig, frame):
            """Handle Ctrl+C gracefully."""
            print("\n\nMonitoring stopped.")
            sys.exit(0)

        # Set up signal handler for graceful exit
        signal.signal(signal.SIGINT, signal_handler)

        try:
            while True:
                self._display_stats_iteration()
                time.sleep(self.interval)
        except KeyboardInterrupt:
            print("\n\nMonitoring stopped.")

    def _display_stats_iteration(self) -> None:
        """Display one iteration of stats.

        Redirected output keeps every refresh instead of overwriting it:
        clearing a pipe or a file would only write escape sequences into it.
        """
        if sys.stdout.isatty():
            os.system("clear" if os.name == "posix" else "cls")

        print("AGENT STATS - Press Ctrl+C to stop")
        print("=" * 80)

        try:
            response = self.client.send_command("stats")

            if response:
                if response.get("status") == "success":
                    output = self.formatter.format_stats_output(
                        response.get("data", {})
                    )
                    print(output)
                else:
                    print(self.formatter.format_error(response))
            else:
                print(f"Error: Cannot connect to ZMQ address {self.client.zmq_address}")
                print("Is the orchestrator running with command interface enabled?")

        except Exception as e:
            print(f"Error: {e}")

        # Output to a pipe is block-buffered: without this the refreshes only
        # surface when the buffer fills up, or never if the command is killed.
        sys.stdout.flush()


class CommandRouter:
    """Routes commands to appropriate command handlers."""

    def __init__(self, client: CommandClient, formatter: "OutputFormatter"):
        self.client = client
        self.formatter = formatter
        self._commands = {
            "orchestrator": OrchestratorCommand(client, formatter),
            "stats": StatsCommand(client, formatter),
        }

    def route_command(self, args: argparse.Namespace) -> None:
        """Route the command to the appropriate handler."""
        command_type = self._determine_command_type(args)

        if command_type in self._commands:
            self._commands[command_type].execute(args)
        else:
            raise ValueError(f"Unknown command type: {command_type}")

    def _determine_command_type(self, args: argparse.Namespace) -> str:
        """Determine the type of command based on the arguments."""
        if hasattr(args, "interval"):  # stats command
            return "stats"
        else:
            return "orchestrator"


class ArgumentParser:
    """Handles CLI argument parsing."""

    @staticmethod
    def create_parser() -> argparse.ArgumentParser:
        """Create and configure the argument parser."""
        parser = argparse.ArgumentParser(description="PyOrchestrate CLI")
        parser.add_argument(
            "--version",
            "-v",
            action="version",
            version=f"PyOrchestrate version {CLIConstants.VERSION}",
        )

        subparsers = parser.add_subparsers(dest="command")

        # Project creation command
        ArgumentParser._add_create_command(subparsers)

        # Orchestrator commands
        ArgumentParser._add_orchestrator_commands(subparsers)

        # Stats command
        ArgumentParser._add_stats_command(subparsers)

        # Manifest commands
        ArgumentParser._add_manifest_commands(subparsers)
        ArgumentParser._add_apply_command(subparsers)

        return parser

    @staticmethod
    def _add_create_command(subparsers) -> None:
        """Add the create command parser."""
        parser = subparsers.add_parser(
            "create",
            help="Create a new project, asking what it needs",
            description=(
                "Create a new project that runs at once. On a terminal it asks for "
                "each choice that is not given here; elsewhere it takes the defaults."
            ),
        )
        parser.add_argument(
            "name",
            nargs="?",
            type=ArgumentParser._directory_name,
            help="Directory of the project, . for the current one",
        )
        parser.add_argument(
            "--template",
            choices=["manifest", "python"],
            help="Start from a YAML manifest (default) or from a Python script",
        )
        parser.add_argument(
            "--agent",
            choices=["periodic", "looping", "base"],
            help="First agent: runs at intervals (default), continuously, or once",
        )
        parser.add_argument(
            "--gateway",
            action=argparse.BooleanOptionalAction,
            help="Expose the agent over HTTP, on port 8001 (default: no)",
        )
        parser.add_argument(
            "--allow",
            choices=["development", "production", "monitoring", "read_only"],
            help="What the CLI and the web console may do (default: development)",
        )
        parser.add_argument(
            "--port",
            type=ArgumentParser._port,
            default=5555,
            help="Port the CLI connects to (default: 5555)",
        )
        size = parser.add_mutually_exclusive_group()
        size.add_argument(
            "--full",
            action="store_true",
            default=None,
            help="Add a plugin, a test, pyproject.toml, .gitignore, README (default)",
        )
        size.add_argument(
            "--minimal",
            dest="full",
            action="store_false",
            default=None,
            help="Only the agent and the file that starts it",
        )
        parser.add_argument(
            "--yes", action="store_true", help="Ask nothing and take the defaults"
        )

    @staticmethod
    def _directory_name(text: str) -> str:
        if not text.strip():
            raise argparse.ArgumentTypeError("must not be empty")
        return text

    @staticmethod
    def _add_orchestrator_commands(subparsers) -> None:
        """Add orchestrator management command parsers."""
        orchestrator_commands = [
            ("ps", "List all agents and their status"),
            ("status", "Get orchestrator or agent status"),
            ("workloads", "List workloads"),
            ("workload-status", "Inspect workload status and template revisions"),
            ("scale", "Set a Deployment replica target"),
            ("cancel", "Cancel a Job"),
            ("run-job", "Run a Job, for the first time or again"),
            ("reported-state", "Show the state that the agents report"),
            ("commands", "List allowed commands for this orchestrator"),
            ("shutdown", "Shutdown the orchestrator gracefully"),
            ("history", "Get event history with optional filtering"),
            ("history-stats", "Get aggregated event statistics"),
            ("capabilities", "List the Services and their capabilities"),
            ("invoke", "Call a capability of a Service and print its result"),
            ("agents", "Show how the agent classes in use are made"),
        ]

        for cmd_name, cmd_help in orchestrator_commands:
            cmd_parser = subparsers.add_parser(cmd_name, help=cmd_help)
            cmd_parser.add_argument(
                "--socket",
                default=CLIConstants.DEFAULT_ZMQ_ADDRESS,
                help=f"ZeroMQ address (default: {CLIConstants.DEFAULT_ZMQ_ADDRESS})",
            )

            if cmd_name in {"workload-status", "scale", "cancel", "run-job"}:
                cmd_parser.add_argument("workload_name")
                if cmd_name == "scale":
                    cmd_parser.add_argument("replicas", type=int)
            elif cmd_name == "reported-state":
                cmd_parser.add_argument(
                    "workload_name", nargs="?", help="Workload name"
                )
            elif cmd_name == "status":
                cmd_parser.add_argument("agent_name", nargs="?", help="Agent name")
            elif cmd_name == "capabilities":
                cmd_parser.add_argument("service", nargs="?", help="Service name")
            elif cmd_name == "agents":
                cmd_parser.add_argument(
                    "class_name", nargs="?", help="Name or identifier of one class"
                )
            elif cmd_name == "invoke":
                ArgumentParser._add_invoke_arguments(cmd_parser)
            elif cmd_name in ["history", "history-stats"]:
                cmd_parser.add_argument(
                    "--last", type=int, help="Number of last events"
                )
                cmd_parser.add_argument(
                    "--agent", type=str, help="Filter by agent name"
                )
                cmd_parser.add_argument(
                    "--type",
                    dest="event_name",
                    type=str,
                    help="Filter by event type",
                )
                cmd_parser.add_argument(
                    "--after-seq", type=int, help="Filter by sequence number"
                )
                if cmd_name == "history":
                    cmd_parser.add_argument(
                        "--no-calls",
                        dest="calls",
                        action="store_const",
                        const=False,
                        help="Leave out the calls to the Services",
                    )

            cmd_parser.add_argument(
                "--format",
                choices=["table", "json"],
                default="table",
                help="Output format",
            )

    @staticmethod
    def _json_object(text: str) -> Dict[str, Any]:
        """Parse ``--args``: argparse reports an invalid value as a usage error."""
        try:
            value = json.loads(text)
        except json.JSONDecodeError as e:
            raise argparse.ArgumentTypeError(f"not valid JSON ({e})")
        if not isinstance(value, dict):
            raise argparse.ArgumentTypeError("must be a JSON object")
        return value

    @staticmethod
    def _positive_seconds(text: str) -> float:
        """Parse ``--timeout``: a finite number of seconds greater than zero."""
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a number: {text!r}")
        if not math.isfinite(value) or value <= 0:
            raise argparse.ArgumentTypeError("must be a number greater than zero")
        return value

    @staticmethod
    def _add_invoke_arguments(invoke_parser: argparse.ArgumentParser) -> None:
        """Add the arguments of ``invoke``."""
        invoke_parser.add_argument("service", help="Service name")
        invoke_parser.add_argument("capability", help="Capability name")
        invoke_parser.add_argument(
            "--replica",
            help="The only replica that may answer, by its full name, as shown by "
            "'capabilities SERVICE' (default: a free one)",
        )
        invoke_parser.add_argument(
            "--args",
            type=ArgumentParser._json_object,
            default={},
            help="Capability arguments as a JSON object (default: {})",
        )
        invoke_parser.add_argument(
            "--timeout",
            type=ArgumentParser._positive_seconds,
            default=None,
            help=(
                "Seconds the call may take, counted from when the orchestrator "
                "receives it; capped by the capability's own timeout, which "
                "applies when this is left out. The CLI waits "
                f"{CLIConstants.INVOKE_MARGIN:g} s more for the answer."
            ),
        )

    @staticmethod
    def _add_stats_command(subparsers) -> None:
        """Add the stats command parser."""
        stats_parser = subparsers.add_parser(
            "stats", help="Display real-time stats of all agents (like docker stats)"
        )
        stats_parser.add_argument(
            "--socket",
            default=CLIConstants.DEFAULT_ZMQ_ADDRESS,
            help=f"ZeroMQ address (default: {CLIConstants.DEFAULT_ZMQ_ADDRESS})",
        )
        stats_parser.add_argument(
            "--interval",
            type=float,
            default=CLIConstants.DEFAULT_STATS_INTERVAL,
            help=f"Refresh interval in seconds (default: {CLIConstants.DEFAULT_STATS_INTERVAL})",
        )

    @staticmethod
    def _port(text: str) -> int:
        """Parse ``--command-port``: a TCP port other than the ephemeral 0."""
        if not (text.isascii() and text.isdecimal() and 1 <= int(text) <= 65535):
            raise argparse.ArgumentTypeError("must be a port between 1 and 65535")
        return int(text)

    @staticmethod
    def _add_manifest_commands(subparsers) -> None:
        """Add ``validate`` and ``run``, which act on a local YAML manifest."""
        for name, summary in (
            ("validate", "Check a YAML manifest without starting anything"),
            ("run", "Run the orchestrator a YAML manifest describes"),
        ):
            parser = subparsers.add_parser(name, help=summary)
            parser.add_argument(
                "-f",
                "--file",
                type=Path,
                default=Path(DEFAULT_MANIFEST),
                help=f"Manifest to read (default: {DEFAULT_MANIFEST})",
            )
            parser.add_argument(
                "--agents",
                default=DEFAULT_AGENTS,
                metavar="MODULE[:ATTRIBUTE]",
                help=(
                    "Python module or package with the agent classes the manifest names, "
                    "or a mapping of names to classes inside it "
                    f"(default: {DEFAULT_AGENTS})"
                ),
            )
            parser.add_argument(
                "--app-dir",
                type=Path,
                default=Path("."),
                help="Directory to import MODULE from (default: the current one)",
            )
            if name == "run":
                parser.add_argument(
                    "--command-port",
                    type=ArgumentParser._port,
                    help=(
                        "Port on 127.0.0.1 for CLI and web clients to inspect the "
                        "orchestrator (default: what the manifest says)"
                    ),
                )

    @staticmethod
    def _generation(text: str) -> int:
        """Parse ``--if-generation``: generations count from 1."""
        if not (text.isascii() and text.isdecimal() and int(text) >= 1):
            raise argparse.ArgumentTypeError("must be an integer greater than zero")
        return int(text)

    @staticmethod
    def _add_apply_command(subparsers) -> None:
        """Add ``apply``, which sends a manifest to the process of ``run``."""
        parser = subparsers.add_parser(
            "apply", help="Apply a changed YAML manifest to the running orchestrator"
        )
        parser.add_argument(
            "-f",
            "--file",
            type=Path,
            default=Path(DEFAULT_MANIFEST),
            help=f"Manifest to read (default: {DEFAULT_MANIFEST})",
        )
        parser.add_argument(
            "--socket",
            default=CLIConstants.DEFAULT_ZMQ_ADDRESS,
            help=f"ZeroMQ address (default: {CLIConstants.DEFAULT_ZMQ_ADDRESS})",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Show the changes without applying"
        )
        parser.add_argument(
            "--prune",
            action="store_true",
            help="Remove the resources that are no longer in the file",
        )
        parser.add_argument(
            "--if-generation",
            type=ArgumentParser._generation,
            metavar="N",
            help="Refuse if the orchestrator is not at generation N",
        )
        parser.add_argument(
            "--wait",
            type=ArgumentParser._positive_seconds,
            metavar="SECONDS",
            help="Wait until every Deployment is ready; exit 1 when the time is over",
        )
        parser.add_argument(
            "--format", choices=["table", "json"], default="table", help="Output format"
        )

    @staticmethod
    def prepare_command_from_args(args: argparse.Namespace) -> None:
        """Prepare command list from parsed arguments."""
        if hasattr(args, "socket"):
            # This is an orchestrator command
            command_name = args.command

            if command_name in WORKLOAD_COMMANDS:
                args.command = [WORKLOAD_COMMANDS[command_name]]
                if getattr(args, "workload_name", None) is not None:
                    args.command.append(args.workload_name)
                if hasattr(args, "replicas"):
                    args.command.append(args.replicas)
            elif command_name == "agents":
                args.command = ["agent_classes"]
                if args.class_name:
                    args.command.append(args.class_name)
            elif command_name == "invoke":
                args.command = [
                    command_name,
                    args.service,
                    args.capability,
                    args.args,
                ]
            elif command_name == "capabilities":
                args.command = [command_name, *filter(None, [args.service])]
            elif hasattr(args, "agent_name") and args.agent_name:
                args.command = [command_name, args.agent_name]
            elif command_name in ["history", "history-stats"]:
                names = ("last", "agent", "event_name", "after_seq", "calls")
                params = {
                    name: value
                    for name in names
                    if (value := getattr(args, name, None)) is not None
                }

                args.command = (
                    [command_name, json.dumps(params)] if params else [command_name]
                )
            else:
                args.command = [command_name]


class CLIApplication:
    """Main CLI application class."""

    def __init__(self):
        self.parser = ArgumentParser.create_parser()
        self.formatter = OutputFormatter()

    def run(self, argv: Optional[List[str]] = None) -> None:
        """Run the CLI application."""
        args = self.parser.parse_args(argv)

        if not hasattr(args, "command") or args.command is None:
            self.parser.print_help()
            return

        if args.command == "create":
            from PyOrchestrate.scaffold.command import execute_create

            sys.exit(execute_create(args))

        if args.command in {"validate", "run"}:
            # Imported here: these are the only commands that load the engine.
            from PyOrchestrate.manifest.commands import execute

            sys.exit(execute(args))

        if args.command == "apply":
            from PyOrchestrate.manifest.apply_command import execute_apply

            sys.exit(execute_apply(args))

        try:
            # Prepare command arguments
            ArgumentParser.prepare_command_from_args(args)

            # Create client with the requested ZeroMQ address
            zmq_address = getattr(args, "socket", CLIConstants.DEFAULT_ZMQ_ADDRESS)
            client = CommandClient(zmq_address)

            # Route and execute command
            router = CommandRouter(client, self.formatter)
            router.route_command(args)

        except Exception as e:
            print(f"Error: {e}")
            sys.exit(1)


class OutputFormatter:
    """Handles formatting of CLI output."""

    @staticmethod
    def format_response(
        command: str, response_data: Dict[str, Any], output_format: str = "table"
    ) -> str:
        """Format response based on command type and output format."""
        if output_format == "json":
            if response_data.get("status") == "success":
                return json.dumps(
                    response_data.get("data", {}), indent=2, ensure_ascii=False
                )
            else:
                return json.dumps(response_data, indent=2, ensure_ascii=False)

        return OutputFormatter._format_table_output(command, response_data)

    @staticmethod
    def format_error(response_data: Dict[str, Any]) -> str:
        """Render a failed command response as a single ``Error: <text>`` line.

        An expected error of a capability has its code too, as in
        ``Error [out_of_stock]: Only 2 left``, and its data below, if it has any.

        The orchestrator reports why a command failed under ``error``, never
        under ``message``: see
        :meth:`~PyOrchestrate.core.utilities.messaging.ServiceMessage.create_command_response`.
        Reading the wrong key printed ``Error: Unknown error`` for every
        failure, which is what ``stats`` used to do.

        Args:
            response_data: Payload of a response whose ``status`` is ``error``.

        Returns:
            str: The reason reported by the orchestrator, or a generic message
            when the payload carries none.
        """
        text = response_data.get("error") or "Unknown error"
        reason, data = response_data.get("reason"), response_data.get("error_data")
        if reason is None:
            return f"Error: {text}"
        told = f"Error [{reason}]: {text}"
        if data is None:
            return told
        return f"{told}\n{json.dumps(data, indent=2, ensure_ascii=False)}"

    @staticmethod
    def _format_table_output(command: str, response_data: Dict[str, Any]) -> str:
        """Format response as human-readable table output."""
        if response_data.get("status") != "success":
            return OutputFormatter.format_error(response_data)

        data = response_data.get("data", {})

        if command in ["ps"]:
            return OutputFormatter._format_agent_list(data)
        elif command == "status":
            return OutputFormatter._format_status(data)
        elif command == "commands":
            return OutputFormatter._format_allowed_commands(data)
        elif command == "shutdown":
            return OutputFormatter._format_operation(data)
        elif command == "history":
            return OutputFormatter._format_history(data)
        elif command == "history-stats":
            return OutputFormatter._format_history_stats(data)
        elif command == "capabilities":
            return OutputFormatter._format_capabilities(data)
        elif command == "reported_state":
            return OutputFormatter._format_reported_state(data)
        elif command == "agent_classes":
            return format_class_list(data)
        elif command == "agent_class":
            return format_class_card(data)
        elif command == "invoke":
            return json.dumps(data.get("result"), indent=2, ensure_ascii=False)
        else:
            return json.dumps(response_data, indent=2)

    @staticmethod
    def _aligned(rows: List[tuple[str, ...]]) -> str:
        """Lay rows out in columns; the first one is the header."""
        widths = [max(map(len, column)) for column in zip(*rows)]
        return "\n".join(
            "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()
            for row in rows
        )

    @staticmethod
    def _format_reported_state(data: Dict[str, Any]) -> str:
        """Format the state of the agents, one table for each workload.

        Replicas of different versions may have different fields: there is a column
        for each of them, with ``-`` where a replica does not have it.
        """

        def cell(replica: Dict[str, Any], name: str) -> str:
            if name not in replica["values"]:
                return "-"
            value = replica["values"][name]
            # On one line, whatever it holds.
            text = value if isinstance(value, str) else json.dumps(value)
            return " ".join(text.split())

        def reported(replica: Dict[str, Any]) -> str:
            seconds = max(0, int(time.time() - replica["at"]))
            for size, unit in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
                if seconds >= size or size == 1:
                    break
            age = f"{seconds // size}{unit} ago"
            return f"{age}, ended" if replica["ended"] else age

        workloads: Dict[str, List[Dict[str, Any]]] = {}
        for replica in data["replicas"]:
            workloads.setdefault(replica["workload"], []).append(replica)
        tables = []
        for workload, replicas in workloads.items():
            names = dict.fromkeys(
                field["name"] for item in replicas for field in item["fields"]
            )
            rows: List[tuple[str, ...]] = [("AGENT", *names, "REPORTED")]
            for item in replicas:
                values = (cell(item, name) for name in names)
                rows.append((item["agent"], *values, reported(item)))
            tables.append(f"{workload}\n{OutputFormatter._aligned(rows)}")
        return "\n\n".join(tables) or "No agent has reported a state"

    @staticmethod
    def _format_capabilities(data: Dict[str, Any]) -> str:
        """Format the Services, one row per capability.

        The answer about a single Service has no ``without_service``: its replicas
        are shown too.
        """
        header = (
            "SERVICE",
            "WORKLOAD",
            "READY",
            "CAPABILITY",
            "SIDE EFFECTS",
            "DESCRIPTION",
        )
        rows = []
        services = data.get("services", [])
        for entry in services:
            ready = sum(item["ready"] for item in entry["replicas"])
            about = (
                entry["name"],
                entry["workload"],
                f"{ready}/{len(entry['replicas'])}",
            )
            rows += [
                (
                    *about,
                    spec["name"],
                    "yes" if spec["side_effects"] else "no",
                    spec["description"],
                )
                for spec in entry["capabilities"]
            ] or [(*about, "-", "-", "-")]
        parts = [OutputFormatter._aligned([header, *rows]) if rows else "No Services"]
        if "without_service" not in data:
            replicas = [
                (
                    item["name"],
                    item["state"],
                    "yes" if item["ready"] else "no",
                    "yes" if item["busy"] else "no",
                )
                for entry in services
                for item in entry["replicas"]
            ]
            if replicas:
                titles = ("REPLICA", "STATE", "READY", "BUSY")
                parts.append(OutputFormatter._aligned([titles, *replicas]))
            errors = [
                (spec["name"], error["reason"], first_paragraph(error["description"]))
                for entry in services
                for spec in entry["capabilities"]
                for error in spec.get("errors", ())
            ]
            if errors:
                heads = ("CAPABILITY", "EXPECTED ERROR", "MEANING")
                told = [(*names, meaning or "-") for *names, meaning in errors]
                parts.append(OutputFormatter._aligned([heads, *told]))
        elif data["without_service"]:
            names = ", ".join(data["without_service"])
            parts.append(f"Without a Service, so they cannot be called: {names}")
        return "\n\n".join(parts)

    @staticmethod
    def _format_operation(data: Dict[str, Any]) -> str:
        """Format the outcome of start, stop and shutdown.

        These commands answer with a message and, for ``start``, with how the
        worker pool handled the request: an agent can be queued instead of
        started right away, which the message alone does not say.
        """
        message = data.get("message", "Operation completed")
        details = [
            str(detail) for detail in (data.get("status"), data.get("reason")) if detail
        ]

        if details:
            return f"{message} ({', '.join(details)})"

        return message

    @staticmethod
    def _format_agent_list(data: Dict[str, Any]) -> str:
        """Format agent list output."""
        output = []
        agents = data.get("agents", [])

        # The denominator counts the registered agents, not the worker slots:
        # "2/5" with two agents registered reads as three of them being down.
        output.append(
            f"Orchestrator Status: {data.get('running_count', 0)}/{len(agents)} "
            f"agents running ({data.get('max_workers', 0)} worker slots)"
        )

        if data.get("waiting_count", 0) > 0:
            output.append(f"Waiting in queue: {data.get('waiting_count', 0)}")

        output.append("")

        if agents:
            output.append(f"{'Name':<20} {'Status':<10} {'Started':<8} {'In Queue':<8}")
            output.append("-" * 50)
            for agent in agents:
                status = "ALIVE" if agent.get("alive") else "DEAD"
                started = "YES" if agent.get("started") else "NO"
                queued = "YES" if agent.get("in_queue") else "NO"
                output.append(
                    f"{agent['agent_name']:<20} {status:<10} {started:<8} {queued:<8}"
                )
        else:
            output.append("No agents registered")

        return "\n".join(output)

    @staticmethod
    def _format_status(data: Dict[str, Any]) -> str:
        """Format status output."""
        output = []

        if "name" in data:  # Agent status
            output.append(f"Agent: {data['name']}")
            output.append(f"Alive: {data.get('alive', False)}")
            output.append(f"Started: {data.get('started', False)}")
            output.append(f"In Queue: {data.get('in_queue', False)}")
        else:  # Orchestrator status
            output.append(f"Total Agents: {data.get('total_agents', 0)}")
            output.append(f"Running Agents: {data.get('running_agents', 0)}")
            output.append(f"Max Workers: {data.get('max_workers', 0)}")
            output.append(f"Waiting Agents: {data.get('waiting_agents', 0)}")
            output.append(
                f"Command Interface: {'Enabled' if data.get('command_interface_enabled') else 'Disabled'}"
            )
            if data.get("command_zmq_address"):
                output.append(f"ZeroMQ Address: {data['command_zmq_address']}")
            for key, label in (
                ("run_mode", "Run Mode"),
                ("allowed", "Commands"),
                ("gateway", "Gateway"),
            ):
                if data.get(key):
                    output.append(f"{label}: {data[key]}")

        return "\n".join(output)

    @staticmethod
    def _format_allowed_commands(data: Dict[str, Any]) -> str:
        """Format allowed commands output."""
        output = []
        allowed = data.get("allowed_commands", [])
        total_available = data.get("total_available_commands", [])
        restrictions_active = data.get("restrictions_active", False)
        restricted = data.get("restricted_commands", [])

        if restrictions_active:
            output.append("🔒 COMMAND RESTRICTIONS ACTIVE")
            output.append("")
            output.append(f"Allowed commands ({len(allowed)}):")
            for cmd in allowed:
                output.append(f"  ✅ {cmd}")

            if restricted:
                output.append("")
                output.append(f"Restricted commands ({len(restricted)}):")
                for cmd in restricted:
                    output.append(f"  ❌ {cmd}")
        else:
            output.append("🔓 ALL COMMANDS ALLOWED")
            output.append("")
            output.append(f"Available commands ({len(total_available)}):")
            for cmd in total_available:
                output.append(f"  ✅ {cmd}")

        return "\n".join(output)

    @staticmethod
    def _default_store_usage(capacity_info: Dict[str, Any]) -> str:
        """Render the default event store usage as ``<used>/<capacity> events``.

        ``EventStore.get_capacity_info`` reports one entry per storage policy,
        so the figures live under ``stores.__default__`` rather than at the top
        level of the payload.
        """
        default_store = capacity_info.get("stores", {}).get("__default__", {})

        return (
            f"{default_store.get('current_size', 0)}/"
            f"{default_store.get('capacity', 0)} events"
        )

    @staticmethod
    def _format_history(data: Dict[str, Any]) -> str:
        """Format history output."""
        output = []
        events = data.get("events", [])
        count = data.get("count", 0)
        filters = data.get("filters", {})
        capacity_info = data.get("capacity_info", {})

        output.append(f"=== Event History ({count} events) ===")

        if filters:
            filter_parts = []
            if filters.get("agent"):
                filter_parts.append(f"agent={filters['agent']}")
            if filters.get("event_name"):
                filter_parts.append(f"type={filters['event_name']}")
            if filters.get("last"):
                filter_parts.append(f"last={filters['last']}")
            if filters.get("after_seq"):
                filter_parts.append(f"after_seq={filters['after_seq']}")

            if filters.get("calls") is False:
                filter_parts.append("no calls")

            if filter_parts:
                output.append(f"Filters: {', '.join(filter_parts)}")

        output.append(f"Buffer: {OutputFormatter._default_store_usage(capacity_info)}")
        kept = capacity_info.get("stores", {}).get("CAPABILITY_INVOKED", {})
        if kept.get("current_size"):
            output.append(f"Calls: {kept['current_size']}/{kept.get('capacity', 0)}")
        output.append("")

        if events:
            output.append(
                f"{'SEQ':<6} {'TIME':<19} {'CATEGORY':<12} {'EVENT NAME':<20} {'AGENT':<15} {'SEV':<5}"
            )
            output.append("-" * 80)
            for event in events:
                timestamp = event.get("timestamp", "")[:19]
                category = event.get("category", "")[:11]
                event_type = event.get("event_name", "")[:19]
                agent = (event.get("agent") or "")[:14]
                severity = event.get("severity", "")[:4]
                seq = event.get("seq", 0)

                output.append(
                    f"{seq:<6} {timestamp:<19} {category:<12} {event_type:<20} {agent:<15} {severity:<5}"
                )
        else:
            output.append("No events found")

        return "\n".join(output)

    @staticmethod
    def _format_history_stats(data: Dict[str, Any]) -> str:
        """Format history stats output."""
        output = []
        statistics = data.get("statistics", {})
        capacity_info = data.get("capacity_info", {})
        agent_filter = data.get("agent_filter")
        timestamp = data.get("timestamp", "")

        output.append("=== Event Statistics ===")
        output.append(f"Timestamp: {timestamp}")
        if agent_filter:
            output.append(f"Agent Filter: {agent_filter}")
        # The two figures below measure different things and are expected to
        # diverge: the buffers report what is still retained, the breakdown
        # counts everything recorded since start. Label them accordingly.
        output.append(
            f"Default buffer: {OutputFormatter._default_store_usage(capacity_info)}"
        )
        output.append(
            f"Retained in all buffers: "
            f"{capacity_info.get('summary', {}).get('total_events_approx', 0)} events"
        )
        output.append("")

        by_type = statistics.get("by_type", {})
        if by_type:
            output.append("Event Type Breakdown (recorded since start):")
            sorted_events = sorted(by_type.items(), key=lambda x: x[1], reverse=True)
            for event_type, count in sorted_events:
                output.append(f"  {event_type:<25} {count:>6}")
        else:
            output.append("No event statistics available")

        return "\n".join(output)

    @staticmethod
    def format_stats_output(data: Dict[str, Any]) -> str:
        """Format stats output for real-time monitoring."""
        output = []

        # Orchestrator info
        orch_data = data.get("orchestrator", {})
        timestamp = data.get("timestamp", "")

        output.append(f"Timestamp: {timestamp}")
        output.append(
            f"Running: {orch_data.get('running_agents', 0)}/{orch_data.get('max_workers', 0)} agents"
        )
        output.append(f"Waiting: {orch_data.get('waiting_agents', 0)} agents")
        output.append("")

        # Agent stats table
        agents = data.get("agents", [])
        if agents:
            output.append(
                f"{'NAME':<20} {'STATUS':<8} {'PID':<8} {'CPU %':<8} {'MEM MB':<10} {'MEM %':<8} {'THREADS':<8} {'UPTIME':<12}"
            )
            output.append("-" * 90)

            for agent in agents:
                name = agent.get("name", "")[:19]
                status = "ALIVE" if agent.get("alive") else "DEAD"
                pid = str(agent.get("pid", "N/A"))[:7]
                cpu = str(agent.get("cpu_percent", "N/A"))[:7]
                mem_mb = str(agent.get("memory_mb", "N/A"))[:9]
                mem_pct = str(agent.get("memory_percent", "N/A"))[:7]
                threads = str(agent.get("threads", "N/A"))[:7]
                uptime = str(agent.get("uptime", "N/A"))[:11]

                output.append(
                    f"{name:<20} {status:<8} {pid:<8} {cpu:<8} {mem_mb:<10} {mem_pct:<8} {threads:<8} {uptime:<12}"
                )
        else:
            output.append("No agents registered")

        return "\n".join(output)


def main() -> None:
    """Entry point for the CLI application."""
    app = CLIApplication()
    app.run()


if __name__ == "__main__":
    main()
