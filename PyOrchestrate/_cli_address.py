"""Which orchestrator the CLI talks to, and what to do when none answers."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import socket
import time

from rich.text import Text

from PyOrchestrate._cli_screen import SOFT, show, show_failure, show_warning, table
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
        unused: Why the manifest, which is there, did not give it. None if there is
            nothing wrong.
    """

    url: str
    source: str
    unused: str | None = field(default=None, compare=False)


def _port_of(manifest: Path) -> int | None:
    """Return the port of the commands in a manifest, None if it does not tell.

    Raises:
        ManifestError: The manifest is there and cannot be read, or is wrong.
        ImportError: What reads it cannot be imported.
    """
    if not os.path.exists(manifest):
        return None
    settings, place = load_manifest(manifest), ""
    for key in ("orchestrator", "commands"):
        if key not in settings:
            return None
        found, place = settings[key], f"{place}.{key}".lstrip(".")
        if not isinstance(found, dict):
            raise ManifestError(f"{manifest}: {place}: must be a mapping")
        settings = found
    port = settings.get("port", DEFAULT_PORT)
    if type(port) is not int:
        raise ManifestError(f"{manifest}: {place}.port: must be a whole number")
    return port


def find_address(given: str | None, manifest: Path = Path(DEFAULT_MANIFEST)) -> Address:
    """Return the address to use: the first that is there of the four sources.

    Nothing is printed: what is wrong with the manifest is in the address.

    Args:
        given: The value of ``--socket``, None without it. An empty one is an address
            that does not work, not a missing one: the others may be of someone else.
        manifest: Where to read the port when neither the option nor the variable tell.
    """
    if given is not None:
        return Address(given, "--socket")
    if variable := os.environ.get(VARIABLE):
        return Address(variable, VARIABLE)
    unused = None
    try:
        if (port := _port_of(manifest)) is not None:
            return Address(f"tcp://127.0.0.1:{port}", str(manifest))
    except (ManifestError, ImportError) as error:
        unused = str(error)
    return Address(f"tcp://127.0.0.1:{DEFAULT_PORT}", "the default", unused)


def warn_of_manifest(address: Address) -> None:
    """Say that a manifest is there and did not give the address, if it is so.

    The command goes on, and may reach another orchestrator than the one of the
    directory.
    """
    if address.unused:
        show_warning(f"using {address.url}, not the port in {address.unused}")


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
