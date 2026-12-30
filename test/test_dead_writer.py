"""An agent that dies while it writes must not affect the others."""

import multiprocessing
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.slow

RUNNER = Path(__file__).with_name("dead_writer_runner.py")
METHODS = [
    method
    for method in ("spawn", "fork", "forkserver")
    if method in multiprocessing.get_all_start_methods()
]


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("case", ["HoldsTheLock", "LeavesHalfAMessage", "DiesWriting"])
def test_agent_that_dies_writing_leaves_the_others_alone(method, case):
    result = subprocess.run(
        [sys.executable, str(RUNNER), method, case],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=90,
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "dead: OutcomeKind.FAILED",
        "exit code: 7",
        "processtask: OutcomeKind.SUCCEEDED",
        "processtask ready: True",
        "threadtask: OutcomeKind.SUCCEEDED",
        "threadtask ready: True",
        "answer: 42",
        "shut down: True",
    ]
