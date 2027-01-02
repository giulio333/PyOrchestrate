import argparse
import errno
from functools import partial
import io
import math
import os
import json
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Any, NoReturn, Optional

from rich.console import RenderableType

from PyOrchestrate import __version__
from PyOrchestrate._cli_address import (
    VARIABLE,
    answers,
    find_address,
    show_unreachable,
    warn_of_manifest,
)
from PyOrchestrate._cli_complete import (
    HIDDEN,
    SHELLS,
    commands_of,
    given_socket,
    print_candidates,
    read_words,
    script,
)
from PyOrchestrate._cli_help import (
    COMMANDS,
    PROGRAM,
    HelpParser,
    UsageError,
    overview,
    show_hint,
)
from PyOrchestrate._cli_logs import run_logs
from PyOrchestrate._cli_names import hint, names_for, nearest, quick_ask
from PyOrchestrate._cli_screen import (
    BAD,
    plain_text,
    repeat,
    safe,
    show,
    show_failure,
)
from PyOrchestrate._cli_status import Refused, status_view
from PyOrchestrate._cli_tables import renderable
from PyOrchestrate.client import WORKLOAD_COMMANDS, OrchestratorUnavailable, request
from PyOrchestrate.core.capabilities.service import valid_name
from PyOrchestrate.manifest.yaml_loader import DEFAULT_AGENTS, DEFAULT_MANIFEST


class CLIConstants:
    """Constants used throughout the CLI application."""

    #: Alias of :data:`PyOrchestrate.__version__`, which reads the distribution
    #: metadata: the version is declared only in ``pyproject.toml``. Kept as an
    #: attribute so existing readers of ``CLIConstants.VERSION`` keep working.
    VERSION = __version__
    DEFAULT_ZMQ_ADDRESS = "tcp://127.0.0.1:5555"
    SOCKET_HELP = (
        f"ZeroMQ address of the orchestrator (default: {VARIABLE}, then the port in "
        f"{DEFAULT_MANIFEST}, then {DEFAULT_ZMQ_ADDRESS})"
    )
    DEFAULT_STATS_INTERVAL = 2.0
    #: Seconds the CLI waits for the orchestrator to answer a command.
    COMMAND_TIMEOUT = 10.0
    #: Seconds ``logs`` waits: short, to tell soon that the orchestrator stopped.
    LOGS_TIMEOUT = 3.0
    #: Lines ``logs`` starts from.
    LOGS_LAST = 50
    #: Seconds ``invoke`` waits beyond the call's own limit (the capability's
    #: timeout, or ``--timeout``), so the orchestrator's 504 arrives first.
    INVOKE_MARGIN = 5.0
    #: Limit assumed for a capability whose timeout cannot be read: the default
    #: timeout of ``@capability``.
    DEFAULT_CAPABILITY_TIMEOUT = 30.0


class CommandClient:
    """Sends the commands of the CLI to an orchestrator."""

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


def print_refusal(response: Dict[str, Any]) -> None:
    """Print why the orchestrator refused, with the data of the error if any."""
    show_failure(
        response.get("error") or "Unknown error", reason=response.get("reason")
    )
    if (data := response.get("error_data")) is not None:
        show(safe(json.dumps(data, indent=2, ensure_ascii=False)))


class OrchestratorCommand(BaseCommand):
    """Handles orchestrator management commands."""

    def execute(self, args: argparse.Namespace) -> None:
        """Execute orchestrator command."""
        try:
            command_args = args.command[1:]
            if args.command[0] == "invoke":
                self._invoke(args, command_args)
                return
            if args.command[0] == "logs":
                self._logs(args)
                return
            if getattr(args, "watch", False):
                self._watch(args, command_args)
                return
            if args.command[0] in {"status", "workload_status"}:
                self._status(args, command_args)
                return
            response = self.client.send_command(args.command[0], command_args)

            if response:
                self._print_response(args, response)
            else:
                self._print_unreachable()

        except RuntimeError as e:
            show_failure(str(e))

    def _ask(
        self,
        command: str,
        args: List[Any],
        timeout: float = CLIConstants.COMMAND_TIMEOUT,
    ) -> Dict[str, Any]:
        """Send a command and return its answer.

        Raises:
            RuntimeError: No answer came, or the request could not be sent.
        """
        response = self.client.send_command(command, args, timeout=timeout)
        if response is None:
            raise RuntimeError(self._no_answer(timeout))
        return response

    def _view(self, command: str, args: List[Any]) -> RenderableType:
        """Ask what a command shows, and lay it out.

        Raises:
            Refused: If the orchestrator refuses.
            RuntimeError: If it does not answer.
        """
        if command in {"status", "workload_status"}:
            return status_view(self._ask, args[0] if args else None)
        response = self._ask(command, args)
        if response.get("status") != "success":
            raise Refused(response)
        return renderable(command, response.get("data", {}))

    def _watch(self, args: argparse.Namespace, command_args: List[Any]) -> None:
        """Show a command again and again, until Ctrl+C."""

        def draw() -> RenderableType:
            try:
                return self._view(args.command[0], command_args)
            except RuntimeError as e:
                return safe(e, BAD)  # It may come back.

        try:
            repeat(draw, CLIConstants.DEFAULT_STATS_INTERVAL)
        except Refused as refused:
            self._refused(args, refused.response)

    def _logs(self, args: argparse.Namespace) -> None:
        """Run ``logs``."""
        try:
            run_logs(
                partial(self._ask, timeout=CLIConstants.LOGS_TIMEOUT),
                args.name,
                level=args.level,
                text=args.grep,
                last=args.last,
                follow=args.follow,
                as_json=args.format == "json",
            )
        except Refused as refused:
            self._refused(args, refused.response)

    def _status(self, args: argparse.Namespace, command_args: List[Any]) -> None:
        """Run ``status`` and ``workload-status``.

        In JSON the answer of the orchestrator does not change: ``status NAME`` is an
        agent, and a workload only where there is no agent with that name.
        """
        if args.format == "json":
            response = self._ask(args.command[0], command_args)
            if response.get("code") == 404 and args.command[0] == "status":
                workload = self._ask("workload_status", command_args)
                if workload.get("status") == "success":
                    response = workload
            self._print_response(args, response)
            return
        try:
            show(self._view(args.command[0], command_args))
        except Refused as refused:
            self._refused(args, refused.response)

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
        if output_format == "json":
            print(self.formatter.format_response(command, response, output_format))
        elif response.get("status") == "success":
            show(renderable(command, response.get("data", {})))
        else:
            self._refused(args, response)

    def _refused(self, args: argparse.Namespace, response: Dict[str, Any]) -> None:
        """Print a refusal and, for a name that nobody has, those that there are."""
        if getattr(args, "format", "") == "json":
            print(self.formatter.format_response(args.typed, response, "json"))
            return
        print_refusal(response)
        if response.get("code") != 404:
            return
        ask = quick_ask(self.client.zmq_address)
        if args.typed == "invoke":
            names = names_for("invoke", ask, args.service, args.capability)
            kinds = {"Services": "service", "Capabilities": "capability"}
            field = kinds.get(names.kind, "replica") if names else "service"
            show_hint(hint(names, getattr(args, field)))
            return
        names = names_for(args.typed, ask)
        fields = ("workload_name", "agent_name", "name", "class_name", "service")
        typed = next((v for key in fields if (v := getattr(args, key, None))), None)
        show_hint(hint(names, typed))

    def _print_unreachable(self) -> None:
        """Report that something listens at the address, and did not answer."""
        show_failure(self._no_answer())

    def _no_answer(self, timeout: float = CLIConstants.COMMAND_TIMEOUT) -> str:
        return f"No answer from {self.client.zmq_address} within {timeout:g} s"


class StatsCommand(BaseCommand):
    """Handles real-time stats monitoring."""

    def execute(self, args: argparse.Namespace) -> None:
        """Display the stats of all agents until Ctrl+C."""
        try:
            repeat(self._draw, args.interval)
        except Refused as refused:
            print_refusal(refused.response)

    def _draw(self) -> RenderableType:
        """Ask for the stats once and lay them out.

        An orchestrator that does not answer may come back: it is told in the place of
        the stats.

        Raises:
            Refused: If the orchestrator refuses, which it would do again.
        """
        try:
            response = self.client.send_command("stats")
        except RuntimeError as e:
            return safe(e, BAD)
        if response is None:
            return safe(f"No answer from {self.client.zmq_address}", BAD)
        if response.get("status") != "success":
            raise Refused(response)
        return renderable("stats", response.get("data", {}))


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


_NAMED = {
    "workload-status": ("WORKLOAD", "The Deployment or the Job to show"),
    "scale": ("DEPLOYMENT", "The Deployment to change"),
    "cancel": ("JOB", "The Job to cancel"),
    "run-job": ("JOB", "The Job to run"),
}
"""The commands that need the name of a workload, and how it is called there."""


class ArgumentParser:
    """Handles CLI argument parsing."""

    @staticmethod
    def create_parser() -> argparse.ArgumentParser:
        """Create and configure the argument parser."""
        parser = HelpParser(prog=PROGRAM)
        parser.add_argument(
            "--version",
            "-v",
            action="version",
            help="Show the version and exit",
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

        subparsers.add_parser("completion").add_argument(
            "shell",
            choices=SHELLS,
            metavar="SHELL",
            help="The one you use: bash, zsh or fish",
        )
        return parser

    @staticmethod
    def _add_create_command(subparsers) -> None:
        """Add the create command parser."""
        parser = subparsers.add_parser(
            "create",
        )
        parser.add_argument(
            "name",
            nargs="?",
            metavar="NAME",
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
            help="What the CLI may do (default: development). The web console and AI "
            "can only look until you name them",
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
        local = {"create", "validate", "run", "apply", "stats", "completion"}
        for cmd_name in COMMANDS:
            if cmd_name in local:
                continue
            cmd_parser = subparsers.add_parser(cmd_name)
            cmd_parser.add_argument(
                "--socket", metavar="ADDRESS", help=CLIConstants.SOCKET_HELP
            )

            if cmd_name in _NAMED:
                metavar, about = _NAMED[cmd_name]
                cmd_parser.add_argument("workload_name", metavar=metavar, help=about)
                if cmd_name == "scale":
                    cmd_parser.add_argument(
                        "replicas",
                        type=int,
                        metavar="REPLICAS",
                        help="How many it must have, 0 for none",
                    )
            elif cmd_name == "reported-state":
                cmd_parser.add_argument(
                    "workload_name",
                    nargs="?",
                    metavar="WORKLOAD",
                    help="Only this workload (default: all of them)",
                )
            elif cmd_name == "status":
                cmd_parser.add_argument(
                    "agent_name",
                    nargs="?",
                    metavar="NAME",
                    help="A workload, or else an agent (default: everything)",
                )
            elif cmd_name == "logs":
                ArgumentParser._add_logs_arguments(cmd_parser)
            elif cmd_name == "capabilities":
                cmd_parser.add_argument(
                    "service",
                    nargs="?",
                    metavar="SERVICE",
                    help="Only this Service, with its replicas",
                )
            elif cmd_name == "agents":
                cmd_parser.add_argument(
                    "class_name",
                    nargs="?",
                    metavar="CLASS",
                    help="Only this class, in detail, by its name or identifier",
                )
            elif cmd_name == "invoke":
                ArgumentParser._add_invoke_arguments(cmd_parser)
            elif cmd_name == "history":
                cmd_parser.add_argument(
                    "--last", type=int, metavar="N", help="Only the latest N events"
                )
                cmd_parser.add_argument(
                    "--agent", type=str, metavar="NAME", help="Only of this agent"
                )
                cmd_parser.add_argument(
                    "--type",
                    dest="event_name",
                    type=str,
                    metavar="EVENT",
                    help="Only this event, such as agent_ready or agent_error",
                )
                cmd_parser.add_argument(
                    "--after-seq",
                    type=int,
                    metavar="SEQ",
                    help="Only what comes after this sequence number",
                )
                cmd_parser.add_argument(
                    "--no-calls",
                    dest="calls",
                    action="store_const",
                    const=False,
                    help="Leave out the calls to the Services",
                )
            elif cmd_name == "history-stats":
                # Its counters are totals since the start: no events to choose from.
                cmd_parser.add_argument(
                    "--agent", type=str, metavar="NAME", help="Only of this agent"
                )

            if cmd_name in {"status", "ps", "workloads"}:
                cmd_parser.add_argument(
                    "-w",
                    "--watch",
                    action="store_true",
                    help="Show it again every 2 seconds, until Ctrl+C",
                )
            cmd_parser.add_argument(
                "--format",
                choices=["table", "json"],
                default="table",
                help="For people, or for a script (default: table)",
            )

    @staticmethod
    def _add_logs_arguments(parser: argparse.ArgumentParser) -> None:
        """Add the arguments of ``logs``."""
        parser.add_argument(
            "name",
            nargs="?",
            metavar="WORKLOAD",
            help="Only this workload, or this agent (default: all of them)",
        )
        parser.add_argument(
            "-f",
            "--follow",
            action="store_true",
            help="Go on with the new lines, until Ctrl+C",
        )
        parser.add_argument(
            "--level", help="Lowest level to show, such as info, warning or error"
        )
        parser.add_argument(
            "--last",
            type=ArgumentParser._line_count,
            default=CLIConstants.LOGS_LAST,
            metavar="N",
            help="Lines to start from, up to 1000 (default: %(default)s)",
        )
        parser.add_argument(
            "--grep", metavar="TEXT", help="Only the messages with this text"
        )

    @staticmethod
    def _line_count(text: str) -> int:
        """Parse ``--last`` of ``logs``: the orchestrator gives 1000 lines at most."""
        if not (text.isascii() and text.isdecimal() and 1 <= int(text) <= 1000):
            raise argparse.ArgumentTypeError("must be a number from 1 to 1000")
        return int(text)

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
        invoke_parser.add_argument(
            "service", metavar="SERVICE", help="The Service to call"
        )
        invoke_parser.add_argument(
            "capability", metavar="CAPABILITY", help="Which of its capabilities"
        )
        invoke_parser.add_argument(
            "--replica",
            metavar="NAME",
            help="The only replica that may answer, by its full name, as shown by "
            "'capabilities SERVICE' (default: a free one)",
        )
        invoke_parser.add_argument(
            "--args",
            type=ArgumentParser._json_object,
            default={},
            metavar="JSON",
            help="Capability arguments as a JSON object (default: {})",
        )
        invoke_parser.add_argument(
            "--timeout",
            type=ArgumentParser._positive_seconds,
            default=None,
            metavar="SECONDS",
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
        stats_parser = subparsers.add_parser("stats")
        stats_parser.add_argument(
            "--socket", metavar="ADDRESS", help=CLIConstants.SOCKET_HELP
        )
        stats_parser.add_argument(
            "--interval",
            type=ArgumentParser._positive_seconds,
            default=CLIConstants.DEFAULT_STATS_INTERVAL,
            metavar="SECONDS",
            help="Time between two refreshes (default: %(default)g)",
        )

    @staticmethod
    def _port(text: str) -> int:
        """Parse ``--command-port``: a TCP port other than the ephemeral 0."""
        if not (text.isascii() and text.isdecimal() and 1 <= int(text) <= 65535):
            raise argparse.ArgumentTypeError("must be a port between 1 and 65535")
        return int(text)

    @staticmethod
    def _host(text: str) -> str:
        """Parse ``--gateway-host``: what ``GatewayConfig`` takes as ``host``."""
        if not valid_name(text):
            raise argparse.ArgumentTypeError("must be an address, such as 0.0.0.0")
        return text

    @staticmethod
    def _add_manifest_commands(subparsers) -> None:
        """Add ``validate`` and ``run``, which act on a local YAML manifest."""
        for name in ("validate", "run"):
            parser = subparsers.add_parser(name)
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
                parser.add_argument(
                    "--gateway-host",
                    type=ArgumentParser._host,
                    metavar="HOST",
                    help=(
                        "Address the HTTP gateway listens on, such as 0.0.0.0 in a "
                        "container (default: 127.0.0.1)"
                    ),
                )
                parser.add_argument(
                    "--verbose",
                    action="store_true",
                    help="Show the internal messages of the framework too",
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
        parser = subparsers.add_parser("apply")
        parser.add_argument(
            "-f",
            "--file",
            type=Path,
            default=Path(DEFAULT_MANIFEST),
            help=f"Manifest to read (default: {DEFAULT_MANIFEST})",
        )
        parser.add_argument(
            "--socket", metavar="ADDRESS", help=CLIConstants.SOCKET_HELP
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
            "--format",
            choices=["table", "json"],
            default="table",
            help="For people, or for a script (default: table)",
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
        argv = sys.argv[1:] if argv is None else argv
        if argv and argv[0] in HIDDEN:
            print_candidates(argv, self.parser)
            return
        if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
            self._refuse(argv[0])
        try:
            args = self.parser.parse_args(argv)
        except UsageError:
            self._show_names(argv)
            raise

        if args.command is None:
            show(overview(Path()))
            return

        if getattr(args, "watch", False) and args.format == "json":
            self.parser.error("--watch does not go with --format json")

        if args.command == "completion":
            print(script(args.shell), end="")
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
            args.typed = args.command
            ArgumentParser.prepare_command_from_args(args)

            # Create client with the requested ZeroMQ address
            address = find_address(args.socket)
            warn_of_manifest(address)
            if not answers(address.url):
                show_unreachable(address)
                return
            client = CommandClient(address.url)

            # Route and execute command
            router = CommandRouter(client, self.formatter)
            router.route_command(args)

        except Exception as e:
            if _nobody_reads(e):
                raise
            show_failure(str(e))
            sys.exit(1)

    @staticmethod
    def _refuse(command: str) -> NoReturn:
        """Say that a command does not exist, and which one was probably meant."""
        show_failure(f"Unknown command: {command}", error=True)
        meant = nearest(command, COMMANDS)
        told = f"Did you mean {meant}?" if meant else f"See them all: {PROGRAM}"
        show_hint(told, error=True)
        sys.exit(2)

    def _show_names(self, argv: List[str]) -> None:
        """Under an error for a missing name, tell those that there are."""
        command, *rest = argv
        parser = commands_of(self.parser).get(command)
        if parser is None or not (command in _NAMED or command == "invoke"):
            return
        given, _, _ = read_words(rest, parser)
        if len(given) < (2 if command == "invoke" else 1):
            ask = quick_ask(find_address(given_socket(rest)).url)
            show_hint(hint(names_for(command, ask, *given)), error=True)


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

        if response_data.get("status") != "success":
            return OutputFormatter.format_error(response_data)
        return plain_text(renderable(command, response_data.get("data", {})))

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


def _nobody_reads(error: Exception) -> bool:
    """Tell whether an error is a write to a pipe that has closed.

    Windows reports it as an invalid argument, as it does for the name of a file that
    cannot exist: only there the error has a file.
    """
    return isinstance(error, BrokenPipeError) or (
        sys.platform == "win32"
        and isinstance(error, OSError)
        and error.errno == errno.EINVAL
        and error.filename is None
    )


def main() -> None:
    """Entry point for the CLI application."""
    for stream in (sys.stdout, sys.stderr):
        # A sign that the terminal cannot write must not cost the answer.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    app = CLIApplication()
    try:
        try:
            app.run()
        finally:
            sys.stdout.flush()  # Here, where a pipe that has closed can be told.
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError as error:
        if not _nobody_reads(error):
            raise
        # Who was reading is gone, as in `logs | head`. What is left in the buffer has
        # nowhere to go, and the interpreter would complain when it exits.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)


if __name__ == "__main__":
    main()
