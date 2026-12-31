"""A program that is not written in Python, with the processes it starts."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Thread, current_thread, main_thread
import time
from typing import Protocol, TextIO
from uuid import uuid4

from PyOrchestrate.core.logs.line import TEXT_LIMIT

_SLOWEST_LOOK = 0.1
"""Seconds between two looks at a program that has been running for a while."""
_FORCED_END = 1.0
"""Seconds that a program has when its agent is being terminated.

Less than the two that the orchestrator gives to an agent it terminates.
"""
_POSIX = hasattr(os, "killpg")


class _Stop(Protocol):
    def wait(self, timeout: float | None = None) -> bool: ...


def _pauses() -> Iterator[float]:
    """Yield how long to wait before each look: short at first, for a short program."""
    pause = 0.001
    while True:
        yield pause
        pause = min(pause * 2, _SLOWEST_LOOK)


def _notice_signals() -> None:
    """Run the handlers of the signals that have arrived.

    Python does it by itself, but for a process forked by a thread that is not the main
    one, as the orchestrator forks its agents: there 3.13 and 3.14 take note of a
    signal that arrives while bytecode runs, and then forget it. A call to `signal`
    looks for those too, and this one does nothing else.
    """
    if hasattr(signal, "pthread_sigmask"):  # Not on Windows, which does not fork.
        signal.pthread_sigmask(signal.SIG_BLOCK, ())


def is_alive(group: int) -> bool:
    """Tell whether a process group has somebody who has not ended.

    Args:
        group: The id of the group.
    """
    try:
        os.killpg(group, 0)
    except (ProcessLookupError, PermissionError):
        return False  # The second one is macOS, when all of them have ended.
    # Linux finds also those who ended and nobody has waited for. In a container
    # without an init they stay until the container ends.
    processes = Path("/proc")
    if not (processes / "self/stat").exists():
        return True
    return any(_belongs(stat, group) for stat in processes.glob("[0-9]*/stat"))


def _belongs(stat: Path, group: int) -> bool:
    try:
        fields = stat.read_bytes()
    except OSError:
        return False  # It has just gone.
    # After the name, which may have any character: state, parent, group.
    state, _, its_group = fields.rpartition(b")")[2].split()[:3]
    return int(its_group) == group and state not in (b"Z", b"X")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _KILL_ON_JOB_CLOSE = 0x2000
    _BREAKAWAY_OK = 0x0800
    _EXTENDED_LIMITS = 9

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    def _end_when_this_process_does(program: subprocess.Popen[bytes]) -> None:
        """Have Windows end a program, and what it starts from now on, with us.

        A process that is terminated there runs no other code, so it cannot do it by
        itself. The program is put in a job, which ends its processes when its last
        handle closes. Ours is never closed: Windows does it, however we end. Who is
        started with `CREATE_BREAKAWAY_FROM_JOB` is not in it, as a daemon wants.

        Raises:
            OSError: If Windows refuses, as for a program that has already ended.
        """
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE | _BREAKAWAY_OK
        size = ctypes.sizeof(limits)
        job = _kernel32.CreateJobObjectW(None, None)
        if not (
            job
            and _kernel32.SetInformationJobObject(
                job, _EXTENDED_LIMITS, ctypes.byref(limits), size
            )
            and _kernel32.AssignProcessToJobObject(job, int(program._handle))
        ):
            raise ctypes.WinError(ctypes.get_last_error())


class RunningProgram:
    """A program in a process group of its own, which it shares with what it starts.

    On Windows there are no such groups: a stop ends only the program itself.
    """

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._output: Thread | None = None
        self._write_end = -1
        self._mark = f"{uuid4()}\n"
        """What the agent writes after the last line of the program: when others keep
        the output open, nothing else tells where it ends."""
        self._ending: int | None = None
        """The signal that is ending the process of the agent."""
        self._handlers: dict[int, signal._HANDLER] = {}
        self._ends_with_process = False
        """Whether the program must not outlive the process of the agent."""

    def start(self, command: list[str], say: Callable[[str], object]) -> int:
        """Start the program, with no input.

        Args:
            command: The program and its arguments.
            say: Called with each line the program prints, from another thread.

        Returns:
            The pid of the program.

        Raises:
            OSError: If the program cannot be started.
        """
        read_end, self._write_end = os.pipe()
        # Its reader closes it: to close it elsewhere would wait for the reading.
        output = open(read_end, encoding="utf-8", errors="replace")
        reader = Thread(
            target=self._read, args=(output, say), name="ProgramOutput", daemon=True
        )
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=self._write_end,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # Ignored on Windows.
            )
            _notice_signals()
            if self._ending is not None:
                self._end_with_the_process(self._ending)
            if sys.platform == "win32" and self._ends_with_process:
                with suppress(OSError):  # It may have ended already.
                    _end_when_this_process_does(self._process)
            reader.start()
        except BaseException:
            output.close()
            os.close(self._write_end)
            raise
        self._output = reader
        return self._process.pid

    def _read(self, output: TextIO, say: Callable[[str], object]) -> None:
        with output:
            # The blank line just before the mark comes with it.
            blank = False
            # In parts, if a line is longer than what the logs keep of it.
            while (line := output.readline(TEXT_LIMIT)) not in ("", self._mark):
                if blank:
                    say("")
                blank = line == "\n"
                if not blank:
                    say(line.removesuffix("\n"))

    @property
    def exit_code(self) -> int | None:
        """The exit code of the program, None while it runs."""
        return None if self._process is None else self._process.poll()

    def wait(self, stop: _Stop) -> int | None:
        """Wait for the program to end, or for a stop.

        Returns:
            The exit code, or None if the stop came first.
        """
        for pause in _pauses():
            _notice_signals()
            code = self.exit_code
            if code is not None or stop.wait(pause):
                return code
        raise AssertionError("unreachable")

    def finish_output(self, stop: _Stop, limit: float) -> None:
        """Wait until all that the program printed has been read.

        What is printed from now on, by who has left its group, is not.

        Args:
            stop: The event that asks the agent to stop.
            limit: The most seconds to wait once the stop is asked for.
        """
        if self._output is None:
            return
        with suppress(OSError):  # If the reader has failed, nobody is there.
            # At the start of a line, in one piece whoever else is writing.
            os.write(self._write_end, f"\n{self._mark}".encode())
        os.close(self._write_end)
        deadline = math.inf
        for pause in _pauses():
            _notice_signals()
            if stop.wait(0):
                deadline = min(deadline, time.monotonic() + limit)
            self._output.join(min(pause, max(0.0, deadline - time.monotonic())))
            if not self._output.is_alive() or time.monotonic() >= deadline:
                return

    @property
    def is_over(self) -> bool:
        """Whether the program and what it started have ended."""
        process = self._process
        if process is None:
            return True
        if process.poll() is None:
            return False
        return not _POSIX or not is_alive(process.pid)

    def end(self, timeout: float) -> bool:
        """Ask the program, and what it started, to end.

        Returns:
            Whether they did, within the time they had.
        """
        return self._end("SIGTERM", timeout)

    def kill(self, timeout: float) -> bool:
        """End the program, and what it started, by force.

        Returns:
            Whether they are gone: the system may refuse it, for a program that
            runs as another user.
        """
        return self._end("SIGKILL", timeout)

    def _end(self, name: str, timeout: float) -> bool:
        process = self._process
        if process is None or self.is_over:
            return True
        with suppress(ProcessLookupError, PermissionError):
            if _POSIX:
                os.killpg(process.pid, signal.Signals[name])
            elif name == "SIGKILL":
                process.kill()
            else:
                process.terminate()
        return self.wait_over(timeout)

    def wait_over(self, timeout: float) -> bool:
        """Wait for the program, and what it started, to end by themselves.

        Returns:
            Whether they did, within the time they had.
        """
        deadline = time.monotonic() + timeout
        for pause in _pauses():
            _notice_signals()
            if self.is_over:
                return True
            if (left := deadline - time.monotonic()) <= 0:
                return False
            time.sleep(min(pause, left))
        raise AssertionError("unreachable")

    @contextmanager
    def ended_with_its_agent(self) -> Iterator[None]:
        """End the program too when a signal ends this process; on Windows, when anything does.

        `SIGTERM` is how the orchestrator terminates a process agent that does not
        stop in time, and `SIGHUP` comes from a terminal that closes. The program
        would survive both, being in a session of its own. Only the main thread can
        do it, which is the one of a process agent.
        """
        if current_thread() is not main_thread():
            yield
            return
        self._ends_with_process = True

        def end(number: int, frame: object) -> None:
            self._ending = number
            if self._process is not None:  # Else start() is about to have it.
                self._end_with_the_process(number)

        for name in ("SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)  # Windows has no SIGHUP.
            # One that is ignored, as under nohup, ends nobody.
            if number is not None and signal.getsignal(number) != signal.SIG_IGN:
                self._handlers[number] = signal.signal(number, end) or signal.SIG_DFL
        try:
            yield
        finally:
            for number, handler in self._handlers.items():
                signal.signal(number, handler)
            if self._ending is not None:
                self._end_with_the_process(self._ending)

    def _end_with_the_process(self, number: int) -> None:
        self._ending = None
        if not self.end(_FORCED_END):
            self.kill(0)
        signal.signal(number, self._handlers[number])
        os.kill(os.getpid(), number)
