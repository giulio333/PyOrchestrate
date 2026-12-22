"""The agent that orchestrator.yaml runs. See README.md."""

from dataclasses import dataclass
import shutil

from PyOrchestrate.core.agent import PeriodicThreadAgent
from PyOrchestrate.core.capabilities import capability


@dataclass
class DiskStatus:
    path: str
    free_percent: float
    low: bool


class DiskMonitor(PeriodicThreadAgent):
    """Checks the free space of a disk at every interval."""

    class Config(PeriodicThreadAgent.Config):
        path: str = "/"
        min_free_percent: float = 10.0

    config: Config
    latest: DiskStatus | None = None

    def runner(self) -> None:
        super().runner()
        usage = shutil.disk_usage(self.config.path)
        free = round(usage.free / usage.total * 100, 1)
        low = free < self.config.min_free_percent
        self.latest = DiskStatus(self.config.path, free, low)
        if low:
            self.logger.warning(f"Low space on {self.config.path}: {free}% free")

    @capability(description="Result of the latest disk check")
    def status(self) -> DiskStatus | None:
        return self.latest
