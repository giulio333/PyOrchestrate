"""The help of the CLI: the commands by purpose, and examples before options."""

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.text import Text

from PyOrchestrate._cli_address import answers, find_address
from PyOrchestrate._cli_screen import (
    SOFT,
    TITLE,
    plain_text,
    safe,
    show,
    show_failure,
    table,
)
from PyOrchestrate._cli_tables import apart
from PyOrchestrate.manifest.yaml_loader import DEFAULT_MANIFEST

PROGRAM = "pyorchestrate"
_SITE = "https://pyorchestrate.mintlify.app"
_RUNTIME = "/cli/runtime-commands"
_MANIFEST = "/cli/configuration#run-from-a-yaml-manifest"

_CONNECTION = {"--socket"}
"""Options that few people need: they go at the end."""


@dataclass(frozen=True)
class CommandHelp:
    """What the help says of a command.

    Attributes:
        group: Its purpose: a title of the list, or ``Also`` for the less used ones.
        summary: One sentence, without a full stop.
        examples: Commands that work, each with what it is for.
        page: The page of the documentation, from its root. Empty for the section of the
            command in the runtime commands.
        note: What else is good to know. It may be empty.
    """

    group: str
    summary: str
    examples: tuple[tuple[str, str], ...]
    page: str = ""
    note: str = ""


COMMANDS: dict[str, CommandHelp] = {
    "create": CommandHelp(
        "Project",
        "Create a new project that runs at once",
        (
            ("pyorchestrate create", "ask for each choice"),
            ("pyorchestrate create demo --yes", "take the defaults"),
            ("pyorchestrate create demo --template python", "from a Python script"),
        ),
        "/learn/introduction/project-structure",
        "On a terminal it asks for each choice that is not given; elsewhere it takes the "
        "defaults.",
    ),
    "validate": CommandHelp(
        "Project",
        "Check a manifest without starting anything",
        (
            ("pyorchestrate validate", "orchestrator.yaml, in this directory"),
            ("pyorchestrate validate -f staging.yaml", "another file"),
        ),
        _MANIFEST,
    ),
    "run": CommandHelp(
        "Project",
        "Run the orchestrator a manifest describes, until Ctrl+C",
        (
            ("pyorchestrate run", "orchestrator.yaml, in this directory"),
            ("pyorchestrate run -f staging.yaml", "another file"),
            ("pyorchestrate run --verbose", "with the internal messages"),
        ),
        _MANIFEST,
    ),
    "apply": CommandHelp(
        "Project",
        "Apply a changed manifest to the running orchestrator",
        (
            ("pyorchestrate apply --dry-run", "see what would change"),
            ("pyorchestrate apply", "change it"),
            ("pyorchestrate apply --prune --wait 60", "remove too, and wait"),
        ),
        "/cli/configuration#apply-changes",
    ),
    "status": CommandHelp(
        "Observe",
        "Show what is running, or one workload in detail",
        (
            ("pyorchestrate status", "everything"),
            ("pyorchestrate status sensor", "one workload, or one agent"),
            ("pyorchestrate status --watch", "again every 2 seconds"),
        ),
    ),
    "logs": CommandHelp(
        "Observe",
        "Show what the agents write, the newest last",
        (
            ("pyorchestrate logs", "every agent"),
            ("pyorchestrate logs sensor -f", "one workload, live"),
            ("pyorchestrate logs --level warning", "warnings and errors"),
        ),
    ),
    "stats": CommandHelp(
        "Observe",
        "Show CPU and memory of the agents, live",
        (
            ("pyorchestrate stats", "until Ctrl+C"),
            ("pyorchestrate stats --interval 5", "every 5 seconds"),
        ),
    ),
    "history": CommandHelp(
        "Observe",
        "Show what happened: starts, ends, failures, calls",
        (
            ("pyorchestrate history --last 20", "the latest events"),
            ("pyorchestrate history --agent sensor", "of one agent"),
            ("pyorchestrate history --type agent_error", "only the failures"),
        ),
    ),
    "agents": CommandHelp(
        "Observe",
        "Show how the agent classes in use are made, and what to correct",
        (
            ("pyorchestrate agents", "every class"),
            ("pyorchestrate agents HelloAgent", "one of them, in detail"),
        ),
    ),
    "capabilities": CommandHelp(
        "Observe",
        "Show what can be called, by Service",
        (
            ("pyorchestrate capabilities", "every Service"),
            ("pyorchestrate capabilities stock", "one, with its replicas"),
        ),
    ),
    "scale": CommandHelp(
        "Act",
        "Change how many replicas a Deployment has",
        (
            ("pyorchestrate scale sensor 3", "run three"),
            ("pyorchestrate scale sensor 0", "stop them all"),
        ),
        f"{_RUNTIME}#workload-commands",
    ),
    "run-job": CommandHelp(
        "Act",
        "Run a Job, for the first time or again",
        (("pyorchestrate run-job report", "start a run"),),
        f"{_RUNTIME}#workload-commands",
    ),
    "cancel": CommandHelp(
        "Act",
        "Cancel a Job that is running or waiting",
        (("pyorchestrate cancel report", "stop it"),),
        f"{_RUNTIME}#workload-commands",
    ),
    "invoke": CommandHelp(
        "Act",
        "Call a capability of a Service and print its result",
        (
            ("pyorchestrate invoke stock levels", "without arguments"),
            (
                """pyorchestrate invoke stock buy --args '{"item": "tea"}'""",
                "with arguments",
            ),
        ),
    ),
    "shutdown": CommandHelp(
        "Act",
        "Stop the agents and the orchestrator",
        (("pyorchestrate shutdown", "as Ctrl+C where it runs"),),
    ),
    "ps": CommandHelp(
        "Also",
        "List the agents, with their whole names",
        (
            ("pyorchestrate ps", "every agent"),
            ("pyorchestrate ps --format json", "for a script"),
        ),
    ),
    "workloads": CommandHelp(
        "Also",
        "List the Deployments and the Jobs, all of them",
        (("pyorchestrate workloads", "with their state"),),
        f"{_RUNTIME}#workload-commands",
    ),
    "workload-status": CommandHelp(
        "Also",
        "Show one workload, as status does with its name",
        (("pyorchestrate workload-status sensor", "one workload"),),
        f"{_RUNTIME}#workload-commands",
    ),
    "reported-state": CommandHelp(
        "Also",
        "Show the state the agents report about their work",
        (
            ("pyorchestrate reported-state", "every workload"),
            ("pyorchestrate reported-state sensor", "one of them"),
        ),
    ),
    "history-stats": CommandHelp(
        "Also",
        "Count the events by type",
        (("pyorchestrate history-stats", "since the start"),),
    ),
    "commands": CommandHelp(
        "Also",
        "Show what this orchestrator allows to each client",
        (("pyorchestrate commands", "what the CLI, the console and MCP may do"),),
    ),
    "completion": CommandHelp(
        "Also",
        "Complete commands, options and names with Tab",
        (
            ("pyorchestrate completion zsh", "print what zsh has to load"),
            ("pyorchestrate completion bash", "the same for bash"),
        ),
        "/cli/index#complete-with-tab",
        "To have it in every terminal, add this line to ~/.zshrc or ~/.bashrc:\n"
        '  eval "$(pyorchestrate completion zsh)"',
    ),
}


def page_of(name: str) -> str:
    """Return the page of the documentation about a command, from its root."""
    return COMMANDS[name].page or f"{_RUNTIME}#{name}"


class UsageError(SystemExit):
    """A command line that cannot be read. It was told already, on stderr."""


def _next_step(directory: Path) -> Text:
    """Return what to do from here: what is in the directory tells it."""
    manifest = directory / DEFAULT_MANIFEST
    address = find_address(None, manifest)
    # Nothing else depends on it, so it must not be waited for.
    if answers(address.url, 0.1):
        found, command = f"Running at {address.url}:", "status"
    elif manifest.exists():
        found, command = f"Found {DEFAULT_MANIFEST} here. Start it:", "run"
    else:
        found, command = "Start a new project:", "create"
    return Text.assemble((found, SOFT), f"  {PROGRAM} {command}")


def overview(directory: Path) -> RenderableType:
    """Lay out all the commands, by purpose, and the next step.

    Args:
        directory: Where the user is.
    """
    groups: dict[str, list[tuple[Text, Text]]] = {}
    for name, about in COMMANDS.items():
        row = (Text(f"  {name}"), Text(about.summary, SOFT))
        groups.setdefault(about.group, []).append(row)
    others = ", ".join(row[0].plain.strip() for row in groups.pop("Also"))
    rows = []
    for title, items in groups.items():
        rows += [(Text(title, TITLE), Text()), *items, (Text(), Text())]
    grid = table(["", " "], rows, wraps=[" "])
    grid.show_header = False
    more = Text.assemble(
        ("Also: ", SOFT),
        others,
        ("\nExamples and options:", SOFT),
        f"  {PROGRAM} COMMAND --help",
    )
    return Group(grid, more, Text(), _next_step(directory))


def _shape(action: argparse.Action) -> str:
    """Return how an argument is typed: ``-f, --follow``, ``--level LEVEL``."""
    value = action.metavar if isinstance(action.metavar, str) else None
    if value is None and action.choices is not None:
        value = "|".join(map(str, action.choices))
    if value is None:
        value = action.dest.upper()
    if not action.option_strings:
        return value
    names = ", ".join(action.option_strings)
    return names if action.nargs == 0 else f"{names} {value}"


class HelpParser(argparse.ArgumentParser):
    """A parser with the help and the errors of this module.

    The parsers of the commands are of this class too: ``add_subparsers`` uses the one
    of the parser it is called on.
    """

    @property
    def command(self) -> str:
        """The name of the command, empty for the program itself."""
        return self.prog.partition(" ")[2]

    def usage_line(self) -> str:
        """Return how the command is typed, options aside."""
        if not self.command:
            return f"{PROGRAM} COMMAND [options]"
        words = [self.prog]
        for action in self._actions:
            if not action.option_strings:
                shape = _shape(action)
                words.append(f"[{shape}]" if action.nargs == "?" else shape)
        return " ".join([*words, "[options]"])

    def _section(self, title: str, actions: list[argparse.Action]) -> RenderableType:
        rows = [
            (
                Text(f"  {_shape(action)}"),
                Text((action.help or "") % vars(action), SOFT),
            )
            for action in actions
        ]
        grid = table(["", " "], rows, wraps=[" "])
        grid.show_header = False
        return Group(Text(title, TITLE), grid)

    def _help(self) -> RenderableType:
        about = COMMANDS.get(self.command)
        if about is None:
            return overview(Path())
        examples = table(
            ["", " "],
            [(Text(f"  {line}"), Text(what, SOFT)) for line, what in about.examples],
            wraps=[" "],
        )
        examples.show_header = False
        listed = [action for action in self._actions if action.dest != "help"]
        connection = [a for a in listed if _CONNECTION & set(a.option_strings)]
        sections = {
            "Arguments": [a for a in listed if not a.option_strings],
            "Options": [a for a in listed if a.option_strings and a not in connection],
            "Connection": connection,
        }
        return apart(
            [
                Text(about.summary),
                Text.assemble(("Usage:  ", SOFT), self.usage_line()),
                Group(Text("Examples", TITLE), examples),
                *([Text(about.note)] if about.note else []),
                *(
                    self._section(name, found)
                    for name, found in sections.items()
                    if found
                ),
                Text(f"More: {_SITE}{page_of(self.command)}", SOFT),
            ]
        )

    def format_help(self) -> str:
        """Return the help as plain text."""
        return plain_text(self._help()) + "\n"

    def print_help(self, file=None) -> None:
        """Print the help, in color on a terminal."""
        if file is None:
            show(self._help())
        else:
            print(self.format_help(), file=file)

    def error(self, message: str) -> NoReturn:
        """Print what is wrong with the command line and how it is typed.

        Raises:
            UsageError: Always: it ends the program with status 2.
        """
        show_failure(message[:1].upper() + message[1:], error=True)
        line = Text.assemble(("Usage:  ", SOFT), self.usage_line())
        show(Padding(line, (0, 0, 0, 2), expand=False), error=True)
        raise UsageError(2)


def show_hint(text: str | None, *, error: bool = False) -> None:
    """Print a line under an error, if there is something to say."""
    if text:
        show(safe(f"  {text}", SOFT), error=error)
