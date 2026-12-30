"""A forked agent must not inherit a lock held by a thread it does not have."""

import multiprocessing
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.slow

RUNNER = Path(__file__).with_name("fork_locks_runner.py")


@pytest.mark.skipif(
    "fork" not in multiprocessing.get_all_start_methods(),
    reason="only a forked agent inherits locks",
)
@pytest.mark.parametrize(
    "case", ["logger_lock", "handlers_lock", "stdout_lock", "mixed_starts"]
)
def test_forked_agents_start_while_other_threads_hold_locks(case):
    result = subprocess.run(
        [sys.executable, str(RUNNER), case],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=90,
    )

    assert result.returncode == 0
    assert result.stdout == "started: True, survivors: []\n"
