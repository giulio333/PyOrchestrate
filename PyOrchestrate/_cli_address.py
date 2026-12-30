"""Which orchestrator the CLI talks to, and what to do when none answers."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import socket
import time

from rich.text import Text

from PyOrchestrate._cli_screen import SOFT, show, show_failure, table
from PyOrchestrate.manifest.yaml_loader import (
    DEFAULT_MANIFEST,
    ManifestError,
    load_manifest,
)

VARIABLE = "PYORCHESTRATE_SOCKET"
"""Environment variable with the address, for when ``--socket`` is not given."""

DEFAULT_PORT = 5555

_TCP = re.compile(r"tcp://(?:\[(?P<v6>[^\]]+)\]|(?P<host>[^:\[\]]+)):(?P<port>\d+)")
_PAUSE = 0.05


@dataclass(frozen=True)
class Address:
    """The address of an orchestrator, and what gave it.

    Attributes:
        url: The ZeroMQ address.
        source: ``--socket``, the variable, the path of the manifest or ``the default``.
    """

    url: str
    source: str


def _port_of(manifest: Path) -> int | None:
    """Return the port of the commands in a manifest, None if it does not tell.

    Nothing is said of a file that cannot be read: the command may have nothing to do
    with it.
    """
    try:
        document = load_manifest(manifest)
    except (ManifestError, ImportError):
        return None
    settings = document.get("orchestrator")
    commands = settings.get("commands") if isinstance(settings, dict) else None
    if not isinstance(commands, dict):
        return None
    port = commands.get("port", DEFAULT_PORT)
    return port if type(port) is int else None


def find_address(given: str | None, manifest: Path = Path(DEFAULT_MANIFEST)) -> Address:
    """Return the address to use: the first that is there of the four sources.

    Args:
        given: The value of ``--socket``, None without it. An empty one is an address
            that does not work, not a missing one: the others may be of someone else.
        manifest: Where to read the port when neither the option nor the variable tell.
    """
    if given is not None:
        return Address(given, "--socket")
    if variable := os.environ.get(VARIABLE):
        return Address(variable, VARIABLE)
    if (port := _port_of(manifest)) is not None:
        return Address(f"tcp://127.0.0.1:{port}", str(manifest))
    return Address(f"tcp://127.0.0.1:{DEFAULT_PORT}", "the default")


def answers(url: str, wait: float = 1.0) -> bool:
    """Tell if something listens at an address, trying again for ``wait`` seconds.

    ZeroMQ connects to nothing without a word, so that a command would wait for its whole
    timeout. The wait is for an orchestrator that is starting.

    Args:
        url: A ZeroMQ address. One that is not ``tcp://HOST:PORT`` is not tried, and at
            an empty one there is nobody.
        wait: Seconds to go on trying.
    """
    if not url:
        return False
    found = _TCP.fullmatch(url)
    if found is None:
        return True
    place = (found["v6"] or found["host"], int(found["port"]))
    deadline = time.monotonic() + wait
    while (left := deadline - time.monotonic()) > 0:
        try:
            socket.create_connection(place, timeout=left).close()
            return True
        except (OSError, OverflowError):
            time.sleep(min(_PAUSE, max(0.0, deadline - time.monotonic())))
    return False


def show_unreachable(address: Address, *, error: bool = False) -> None:
    """Say that no orchestrator answers, and what is usually the reason.

    Args:
        address: Where it was looked for.
        error: Print to stderr.
    """
    if not address.url:
        show_failure(f"The address given with {address.source} is empty", error=error)
        return
    show_failure(
        f"No orchestrator answers at {address.url} (from {address.source})", error=error
    )
    start = "start your program"
    if Path(DEFAULT_MANIFEST).exists():
        start = "pyorchestrate run"
    hints = {
        "Not started yet?": start,
        "On another port?": f"add --socket tcp://127.0.0.1:PORT, or set {VARIABLE}",
        "Started from Python?": "its Config needs enable_command_interface=True",
    }
    rows = [(Text(f"  {question}", SOFT), hint) for question, hint in hints.items()]
    grid = table(["", " "], rows, wraps=[" "])
    grid.show_header = False
    show(Text(), error=error)
    show(grid, error=error)
