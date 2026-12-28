"""An agent written with the public paths only, as a user writes it."""

from pathlib import Path

from PyOrchestrate.agent import BaseProcessAgent


class Once(BaseProcessAgent):
    """Writes a file and ends."""

    class Config(BaseProcessAgent.Config):
        path: str = ""

    config: Config

    def execute(self) -> None:
        super().execute()
        Path(self.config.path).write_text("done")
