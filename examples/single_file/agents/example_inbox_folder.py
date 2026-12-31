"""Import the files that arrive in a folder, with two replicas of one agent.

A folder has nothing to wait on, so ``receive()`` looks once and returns: the agent waits
``receive_timeout`` before it looks again, and a stop interrupts that wait.

Every file is always in one place, under ``orders/``::

    inbox/     arrived, nobody has taken it yet
    working/   a replica is importing it
    done/      imported
    failed/    not imported: the log says why

A replica takes a file by moving it to ``working/``. Only one of them can: for the others
the file is no longer there. ``done()`` and ``failed()`` then move it to its last place.

If a replica crashes, or is killed, while it imports a file, the file stays in
``working/`` and nobody takes it again: the replica that replaces it cannot know whether
the import had finished. Look at it, then move it back to ``inbox/`` or away.

Run ``uv run python examples/single_file/agents/example_inbox_folder.py``: it makes six
files, one of them wrong. While it runs, put more in ``orders/inbox``. Write a file under
another name and rename it to ``.txt`` when it is complete, or a replica may take half of it::

    seq 10 > orders/inbox/new.part && mv orders/inbox/new.part orders/inbox/new.txt

Stop it with Ctrl+C.
"""

import time
from pathlib import Path

from PyOrchestrate import DeploymentSpec, Orchestrator
from PyOrchestrate.agent import ConsumerProcessAgent

ORDERS = "orders"


class Importer(ConsumerProcessAgent[Path]):
    """Import the files of a folder, one at a time."""

    class Config(ConsumerProcessAgent.Config):
        folder: str = ORDERS

    config: Config

    def setup(self) -> None:
        root = Path(self.config.folder)
        self.inbox, self.working = root / "inbox", root / "working"
        self.imported, self.rejected = root / "done", root / "failed"
        for folder in (self.inbox, self.working, self.imported, self.rejected):
            folder.mkdir(parents=True, exist_ok=True)

    def receive(self, timeout: float) -> Path | None:
        """Take the first file, if there is one."""
        for file in sorted(self.inbox.glob("*.txt")):
            # The time keeps apart two files that arrive with the same name.
            taken = self.working / f"{time.time_ns()}-{file.name}"
            try:
                file.rename(taken)
            except FileNotFoundError:
                continue  # Another replica was faster.
            return taken
        return None

    def handle(self, message: Path) -> None:
        """Add up the numbers of a file, one for each line."""
        total = sum(int(line) for line in message.read_text().splitlines())
        self.logger.info(f"Imported {message.name}: {total}")

    def done(self, message: Path) -> None:
        message.rename(self.imported / message.name)

    def failed(self, message: Path, error: Exception) -> None:
        message.rename(self.rejected / message.name)


def make_orders(folder: Path) -> None:
    """Put six files in the inbox. The third one has a word among its numbers."""
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 7):
        draft = folder / f"order-{number}.part"
        draft.write_text("10\nmany\n" if number == 3 else f"10\n{number}\n")
        draft.rename(draft.with_suffix(".txt"))


if __name__ == "__main__":
    make_orders(Path(ORDERS) / "inbox")
    with Orchestrator(enable_command_interface=False) as orchestrator:
        orchestrator.apply(DeploymentSpec("importer", Importer, replicas=2))
        print(f"Put .txt files in {ORDERS}/inbox. Ctrl+C to stop.")
