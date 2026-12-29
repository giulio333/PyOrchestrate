"""
Runs examples/single_file/orchestration/example_without_log_files.py the way its
docstring tells a reader to, and looks for what it leaves on disk.
"""

import subprocess
import sys
from pathlib import Path

EXAMPLE = (
    Path(__file__).parent.parent
    / "examples"
    / "single_file"
    / "orchestration"
    / "example_without_log_files.py"
)


def test_the_messages_are_on_the_terminal_and_nothing_is_on_disk(tmp_path):
    result = subprocess.run(
        [sys.executable, str(EXAMPLE)],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "Report ready" in result.stderr
    assert "Nothing to clean" in result.stderr
    assert list(tmp_path.iterdir()) == []
