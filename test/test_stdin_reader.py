"""A main program that waits on stdin while its process agents start."""

import contextlib
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Timer

import pytest

RUNNER = Path(__file__).with_name("stdin_reader_runner.py")


@pytest.mark.skipif(
    "fork" not in multiprocessing.get_all_start_methods(),
    reason="only a forked agent inherits the lock of stdin",
)
@pytest.mark.parametrize("reader", ["read", "input"])
def test_agents_start_while_the_main_thread_reads_stdin(reader):
    process = subprocess.Popen(
        [sys.executable, str(RUNNER), reader],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    assert process.stdin is not None and process.stdout is not None
    # readline() has no timeout: killing the group ends it.
    watchdog = Timer(60, os.killpg, (process.pid, signal.SIGKILL))
    watchdog.start()
    try:
        process.stdin.write("x")
        process.stdin.flush()
        # stdin stays open until here: at its end, the main thread stops reading.
        assert process.stdout.readline() == "job: OutcomeKind.SUCCEEDED\n"

        output, _ = process.communicate(timeout=20)
        assert output == "survivors: []\n"
        assert process.returncode == 0
    finally:
        watchdog.cancel()
        # A stuck agent outlives the runner. macOS refuses to signal a zombie.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
