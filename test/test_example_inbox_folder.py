"""
Runs examples/single_file/agents/example_inbox_folder.py the way its docstring tells a
reader to, and puts more files in its inbox: two replicas share them out.
"""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
import re
import subprocess
import sys

import pytest

from test.processes import WINDOWS, interrupt, interruptible
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

EXAMPLE = (
    Path(__file__).parent.parent
    / "examples"
    / "single_file"
    / "agents"
    / "example_inbox_folder.py"
)
LONG = 60.0


@pytest.fixture
def running(tmp_path) -> Iterator[tuple[Path, Path]]:
    """Start the example in a folder of its own, and return its files and its output."""
    output = tmp_path / "output"
    with output.open("w") as written:
        example = subprocess.Popen(
            [sys.executable, str(EXAMPLE)],
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            stdout=written,
            stderr=written,
            **interruptible(),
        )
        try:
            yield tmp_path / "orders", output
        finally:
            interrupt(example)
            try:
                example.wait(LONG)
            finally:
                example.kill()


def names(folder: Path) -> Counter[str]:
    """Count the files of a folder by the name they had in the inbox."""
    return Counter(file.name.partition("-")[2] for file in folder.glob("*.txt"))


@pytest.mark.xfail(
    WINDOWS,
    reason="on Windows two replicas may both succeed in moving the same file",
    raises=AssertionError,
)
def test_every_file_is_handled_once(running):
    orders, output = running
    # The ones it makes: one of them is not good.
    wait_for(lambda: sum(names(orders / "done").values()) == 5, LONG)
    wait_for(lambda: names(orders / "failed") == {"order-3.txt": 1}, LONG)

    dropped = 0

    def both_have_worked() -> bool:
        nonlocal dropped
        for _ in range(20):
            dropped += 1
            draft = orders / "inbox" / f"more-{dropped}.part"
            draft.write_text("1\n")
            draft.rename(draft.with_suffix(".txt"))
        replicas = re.findall(r"(\S+) \| Imported \S*more-", plain(output))
        return len(set(replicas)) == 2

    wait_for(both_have_worked, LONG)
    wait_for(lambda: not list((orders / "inbox").iterdir()), LONG)
    wait_for(lambda: not list((orders / "working").iterdir()), LONG)

    done = names(orders / "done")
    assert {name for name in done if name.startswith("more-")} == {
        f"more-{number}.txt" for number in range(1, dropped + 1)
    }
    assert set(done.values()) == {1}
    imported = Counter(re.findall(r"Imported \d+-(\S+):", plain(output)))
    assert imported == done
    assert names(orders / "failed") == {"order-3.txt": 1}


def plain(output: Path) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", output.read_text())
