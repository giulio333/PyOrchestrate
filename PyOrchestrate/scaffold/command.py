"""``pyorchestrate create``: ask what the new project needs, then write it."""

import argparse
from dataclasses import dataclass
from importlib.util import find_spec
import os
from pathlib import Path
import shlex
from subprocess import list2cmdline
import sys

from PyOrchestrate.scaffold.project import (
    GATEWAY_PORT,
    ProjectConflictError,
    ProjectOptions,
    write_project,
)

_MODULES = {"manifest": "yaml", "web": "fastapi"}
"""A module each extra installs, to tell whether it is there."""

_TEMPLATES = {
    "manifest": "YAML manifest (orchestrator.yaml)",
    "python": "Python script (starter.py)",
}
_AGENTS = {
    "periodic": "Run at regular intervals (periodic)",
    "looping": "Run continuously (looping)",
    "base": "Run once and finish (base)",
}
_PERMISSIONS = {
    "development": "Everything: scale, shut down, read logs (development)",
    "production": ("Inspect, and call capabilities without side effects (production)"),
    "monitoring": "Inspect only (monitoring)",
}


@dataclass(frozen=True)
class _Questions:
    """Ask on the terminal, or take every default when nobody can answer."""

    asking: bool

    def text(self, question: str, default: str) -> str:
        if not self.asking:
            return default
        return input(f"{question} [{default}]: ").strip() or default

    def choice(self, question: str, choices: dict[str, str]) -> str:
        """Return the key of the choice made; the first one is the default."""
        keys = list(choices)
        if not self.asking:
            return keys[0]
        print(question)
        for number, label in enumerate(choices.values(), start=1):
            print(f"  {number}. {label}")
        by_number = {str(number): key for number, key in enumerate(keys, start=1)}
        while (answer := input("Choice [1]: ").strip() or "1") not in by_number:
            print(f"Enter a number from 1 to {len(keys)}.")
        return by_number[answer]

    def confirm(self, question: str, default: bool) -> bool:
        if not self.asking:
            return default
        hint = "Y/n" if default else "y/N"
        answers = {"": default, "y": True, "yes": True, "n": False, "no": False}
        while (
            answer := input(f"{question} [{hint}]: ").strip().lower()
        ) not in answers:
            print("Enter y or n.")
        return answers[answer]


def _choose(args: argparse.Namespace) -> tuple[Path, ProjectOptions]:
    """Take each choice from its argument, or from its question."""
    # A closed stream is None.
    terminal = all(stream and stream.isatty() for stream in (sys.stdin, sys.stdout))
    ask = _Questions(asking=terminal and not args.yes)
    name = args.name or ask.text("Project name", ProjectOptions.name)
    # Here no shell has expanded the ~ of an answer.
    directory = Path(os.path.expanduser(name))
    template = args.template or ask.choice("How do you want to start it?", _TEMPLATES)
    agents = dict(_AGENTS)
    if args.gateway:
        del agents["base"]
    agent = args.agent or ask.choice("What should your first agent do?", agents)
    gateway = args.gateway
    if gateway is None:
        # An agent that runs once is a Job, and a Service cannot point to one.
        possible = agent != "base" and args.port != GATEWAY_PORT
        gateway = possible and ask.confirm(
            f"Expose the agent over HTTP, on http://127.0.0.1:{GATEWAY_PORT}?", False
        )
    allow = args.allow or ask.choice(
        "What may the CLI do? The web console and AI can only look until you name them",
        _PERMISSIONS,
    )
    full = args.full
    if full is None:
        full = ask.confirm(
            "Add an example plugin, a test, pyproject.toml, .gitignore and a README?",
            True,
        )
    return directory, ProjectOptions(
        directory.resolve().name or ProjectOptions.name,
        template,
        agent,
        gateway,
        allow,
        args.port,
        full,
    )


def _report(directory: Path, options: ProjectOptions, kept: list[str]) -> None:
    """Tell what was made and which commands start it."""
    print(f"\nCreated {options.name} in {directory.resolve()}")
    if kept:
        print(f"Already there, left as they were: {', '.join(kept)}")
    if "pyproject.toml" in kept:
        print(
            "\nAdd this to pyproject.toml, or the project and its test do not find "
            "what they import:\n"
            f'  the dependency "{options.requirement}"\n'
            '  [tool.pytest.ini_options]\n  pythonpath = ["."]'
        )
    if directory.resolve() != Path.cwd():
        # The prompt of Windows takes a single quote as part of the name.
        quoted = list2cmdline if os.name == "nt" else shlex.join
        print(f"\nGo to its directory:\n  cd {quoted([str(directory)])}")
    if any(find_spec(_MODULES[extra]) is None for extra in options.extras):
        print(
            f'\nInstall what it needs, with pip:\n  pip install "{options.requirement}"'
        )
        if options.full and "pyproject.toml" not in kept:
            print("or with uv:\n  uv sync\n  source .venv/bin/activate")
        else:
            print(f'or with uv:\n  uv pip install "{options.requirement}"')
    print(f"\nStart it, and stop it with Ctrl+C:\n  {options.start}")
    print("\nWhile it runs, look at it from another terminal:")
    # A Job has soon ended, and `ps` lists only what is running.
    command = "workloads" if options.agent == "base" else "ps"
    print(f"  pyorchestrate {command}{options.socket}")


def execute_create(args: argparse.Namespace) -> int:
    """Carry out ``create`` and return the exit status.

    Args:
        args: The parsed arguments. ``name``, ``template``, ``agent``,
            ``gateway``, ``allow`` and ``full`` are None when they were not given.
    """
    if args.gateway and (args.agent == "base" or args.port == GATEWAY_PORT):
        why = (
            "--agent base: an agent that runs once is a Job, and the gateway cannot "
            "reach a Job"
            if args.agent == "base"
            else f"--port {GATEWAY_PORT}: the gateway listens there"
        )
        print(f"Error: --gateway does not go with {why}", file=sys.stderr)
        return 2
    try:
        directory, options = _choose(args)
        kept = write_project(directory, options)
    except KeyboardInterrupt:
        print("\nNothing was written", file=sys.stderr)
        return 130
    except EOFError:
        print("\nNothing was written: the input ended", file=sys.stderr)
        return 1
    except ProjectConflictError as error:
        print(
            f"Error: {directory} already has files of the new project; nothing was "
            "written. Move them, or choose another name:",
            *(f"  {path}" for path in error.paths),
            sep="\n",
            file=sys.stderr,
        )
        return 1
    except OSError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    _report(directory, options, kept)
    return 0
