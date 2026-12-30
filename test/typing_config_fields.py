"""Type-checked by `mypy` (listed in `[tool.mypy] files`), never run by pytest.

The constructor of a `Config` takes its fields, inherited ones included, and a type
checker in a user's project knows them. Each mistake below has an ignore: if mypy
stops reporting it, the ignore is unused, and that is an error here.
"""

# mypy: warn-unused-ignores

from typing import TYPE_CHECKING

from PyOrchestrate import Orchestrator
from PyOrchestrate.agent import PeriodicThreadAgent
from PyOrchestrate.config import LoggerConfig


class Download(PeriodicThreadAgent):
    class Config(PeriodicThreadAgent.Config):
        limit = 5  # A new default for a setting of the template.
        url: str = "https://example.com"
        tags: list[str] = []

    config: Config

    def runner(self) -> None:
        super().runner()


class Built(PeriodicThreadAgent.Config):
    """A Config may still write its own constructor."""

    def __init__(self, folder: str) -> None:
        super().__init__(execution_interval=2)
        self.folder = folder


if TYPE_CHECKING:
    Download.Config()
    Download.Config(url="https://example.com/a", tags=["a"])
    Download.Config(limit=3, min_interval=1, execution_interval=0.5)
    Download.Config(logger_config=LoggerConfig(level="INFO"))
    Built("downloads")
    Orchestrator(max_workers=50)
    Orchestrator(Orchestrator.Config(max_workers=50), name="main")

    Download.Config(ulr="https://example.com")  # type: ignore[call-arg]
    Download.Config(url=3)  # type: ignore[arg-type]
    Download.Config(limit="three")  # type: ignore[arg-type]
    Download.Config(execution_interval="1")  # type: ignore[arg-type]
