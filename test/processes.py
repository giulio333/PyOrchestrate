"""How the tests interrupt, end and kill the programs they start, on every system."""

from contextlib import suppress
import os
import signal
import subprocess
import sys
from typing import Any

import psutil
import pytest

try:
    import pty
except ImportError:
    pty = None  # type: ignore[assignment]

WINDOWS = sys.platform == "win32"

needs_pty = pytest.mark.skipif(pty is None, reason="Windows has no pseudo-terminals")
needs_signals = pytest.mark.skipif(
    WINDOWS, reason="Windows has no signals between processes"
)
needs_groups = pytest.mark.skipif(
    WINDOWS,
    reason="Windows has no process groups: a stop does not reach what a program started",
)

KILL = getattr(signal, "SIGKILL", signal.SIGTERM)
"""What `os.kill()` takes to end a process at once: on Windows, any signal does."""
KILLED = signal.SIGTERM.value if WINDOWS else -KILL
"""The exit code of a process ended with `KILL`."""

# Who presses it leaves its own console for that of the program, and ignores the key.
_PRESS_CTRL_C = """
import ctypes, sys
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.FreeConsole()
if not (
    kernel32.AttachConsole(int(sys.argv[1]))
    and kernel32.SetConsoleCtrlHandler(None, True)
    and kernel32.GenerateConsoleCtrlEvent(0, 0)
):
    raise ctypes.WinError(ctypes.get_last_error())
"""


def interruptible() -> dict[str, Any]:
    """Return the options of `Popen` for a program that `interrupt()` can reach.

    A shell makes what it runs in the background ignore Ctrl+C, and a program inherits
    it. On Windows the program also gets a console of its own, or the tests would be
    interrupted with it.
    """
    if sys.platform == "win32":
        import ctypes

        ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"preexec_fn": lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)}


def interrupt(process: subprocess.Popen[Any]) -> None:
    """Press Ctrl+C. On Windows, as in any terminal, its agents get it too."""
    if sys.platform != "win32":
        process.send_signal(signal.SIGINT)
    elif process.poll() is None:
        subprocess.run(
            [sys.executable, "-c", _PRESS_CTRL_C, str(process.pid)],
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=True,
            timeout=20,
        )


def interrupt_group(process: subprocess.Popen[Any]) -> None:
    """Press Ctrl+C as in a terminal, which tells the agents of the program too."""
    if WINDOWS:
        interrupt(process)
    else:
        os.killpg(process.pid, signal.SIGINT)


def ask_to_end(process: subprocess.Popen[Any]) -> None:
    """Send SIGTERM. On Windows it would kill: Ctrl+C is the only way to ask."""
    if WINDOWS:
        interrupt(process)
    else:
        process.send_signal(signal.SIGTERM)


def family(process: subprocess.Popen[Any]) -> list[psutil.Process]:
    """Return a program and what it has started, while it runs."""
    try:
        parent = psutil.Process(process.pid)
        return [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return []


def kill_all(processes: list[psutil.Process]) -> None:
    """Kill those that are still there."""
    for process in processes:
        with suppress(psutil.Error):
            process.kill()


def end_group(process: subprocess.Popen[Any]) -> None:
    """Kill a program started with `start_new_session`, and what it has started."""
    if WINDOWS:
        kill_all(family(process))
    else:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
