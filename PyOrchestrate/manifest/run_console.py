"""What ``pyorchestrate run`` tells of itself on stdout."""

from collections.abc import Callable
import os
from pathlib import Path
import sys
import time
from typing import TextIO

from rich.console import RenderableType
from rich.text import Text

from PyOrchestrate._cli_screen import SOFT, TITLE, duration, safe, show, table
from PyOrchestrate._cli_tables import workload_state
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator
from PyOrchestrate.core.utilities.command_handler import CommandHandler
from PyOrchestrate.manifest.compiler import CommandsConfig, CompiledManifest

_TOLD = {"Ready": "✓", "Done": "✓", "Failed": "✕", "Stopped": "○", "Unconfirmed": "○"}
"""The states worth a line when a workload gets there, each with its sign."""


_WIDEST = 30


def name_width(manifest: CompiledManifest) -> int:
    """Return the columns the names of the agents take, as they are shown."""
    names = [job.name for job in manifest.jobs]
    for deployment in manifest.deployments:
        # The other replicas have an identifier too, shortened.
        more = "-…12345678" if deployment.replicas > 1 else ""
        names.append(deployment.name + more)
    return min(_WIDEST, max(map(len, names), default=0))


def _drop(stream: TextIO) -> None:
    """Send to nowhere what is written to a stream that nobody reads any more.

    What is left in its buffer too: Python would fail to write it when it exits, and
    give its own exit status, 120.
    """
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, stream.fileno())
    os.close(nowhere)


class RunConsole:
    """Tells what was started and how it goes, if someone is watching.

    In a pipe there is only ``Manifest started``, the line that programs wait for.
    Who was watching may go away, as when a connection ends: the agents go on.
    """

    def __init__(
        self, path: Path, manifest: CompiledManifest, commands: CommandsConfig | None
    ) -> None:
        """
        Args:
            path: The file of the manifest.
            manifest: What it describes.
            commands: The command interface in use, None if it is off.
        """
        self._path = path
        self._manifest = manifest
        self._commands = commands
        self._watched = sys.stdout.isatty()
        self._width = name_width(manifest)
        self._states: dict[str, tuple[str, int | None]] = {}
        self._since: dict[str, float] = {}

    def _write(self, write: Callable[[], None]) -> None:
        """Write to stdout, and to nowhere from the first time it cannot be done."""
        try:
            write()
        except OSError:
            self._watched = False
            _drop(sys.stdout)

    def _show(self, part: RenderableType) -> None:
        self._write(lambda: show(part))

    def opening(self) -> None:
        """Tell what is going to run, before any agent writes."""
        if not self._watched:
            return
        self._show(
            Text.assemble(("PyOrchestrate", TITLE), "  ", safe(self._path, SOFT))
        )
        rows = [
            (f"  {name}", kind, about) for name, kind, about in self._descriptions()
        ]
        about = "off: no client can connect"
        if self._commands is not None:
            allowed = self._commands.described()
            about = f"tcp://127.0.0.1:{self._commands.port} ({allowed})"
        grid = table(["", " ", "  "], rows, wraps=["  "])
        grid.show_header = False
        for part in (Text(), grid, Text()):
            self._show(part)
        self._show(Text.assemble(("  Commands  ", SOFT), safe(about)))

    def _descriptions(self) -> list[tuple[str, str, str]]:
        found = []
        for deployment in self._manifest.deployments:
            count = deployment.replicas
            text = f"{count} replica{'' if count == 1 else 's'}"
            if deployment.depends_on:
                text += f", after {', '.join(deployment.depends_on)}"
            found.append((deployment.name, "Deployment", text))
        for job in self._manifest.jobs:
            parts = ["when it is run"] if job.start == "manual" else []
            if job.depends_on:
                parts.append(f"after {', '.join(job.depends_on)}")
            found.append((job.name, "Job", ", ".join(parts)))
        return found

    def started(self, gateway: tuple[str, int] | None) -> None:
        """Tell that every resource was admitted, which is not that it is ready."""
        url = f"http://{gateway[0]}:{gateway[1]}" if gateway else ""
        if not self._watched:
            suffix = f" (gateway: {url})" if url else ""
            self._write(lambda: print(f"Manifest started{suffix}", flush=True))
            return
        if url:
            self._show(Text.assemble(("  Gateway   ", SOFT), safe(url)))
        hint = "  Ctrl+C to stop, --verbose for the internal messages\n"
        self._show(Text(hint, SOFT))

    def follow(self, orchestrator: Orchestrator) -> None:
        """Tell each workload that got ready, ended or failed since the last time."""
        if not self._watched:
            return
        now = time.time()
        for snapshot in orchestrator.workloads():
            state = workload_state(CommandHandler._workload_data(snapshot))
            name = snapshot.name
            # A short Job may run again between two looks: its word is the same.
            reached = (state.word, snapshot.runs_started)
            before = self._states.get(name)
            if reached == before:
                continue
            if before and before[1] != snapshot.runs_started:
                self._since.pop(name, None)
            self._states[name] = reached
            if state.word == "Running":
                self._since[name] = now
            if state.word not in _TOLD:
                continue
            detail = state.detail
            if state.word == "Done" and name in self._since:
                detail = duration(now - self._since[name])
            word = f"{_TOLD[state.word]} {state.word:<7}"
            moment = time.strftime("%H:%M:%S", time.localtime(now))
            line = Text.assemble((moment, SOFT), "  ", (word, state.style), " ")
            told = f"{name:<{self._width}}  {detail}" if detail else name
            self._show(line.append_text(safe(told)))

    def stopping(self) -> None:
        """Tell that the agents were asked to stop: it can take some seconds."""
        if self._watched:
            self._show(Text("\nStopping the agents", SOFT))

    def closed(self) -> None:
        """Leave nothing that cannot be written, once the agents have stopped.

        The logs go to stderr, and loguru says nothing of a line it could not write.
        """
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except OSError:
                _drop(stream)
