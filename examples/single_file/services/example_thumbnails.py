"""Share a long list of work among several processes.

Forty images are made smaller, which takes CPU time. Four processes share them: the
orchestrator gives each call to one that is free. One image is broken: the others go
on, and at the end you know which one failed, and why.

Run with: uv run python examples/single_file/services/example_thumbnails.py
"""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PyOrchestrate import DeploymentSpec, JobSpec, Orchestrator, ServiceSpec
from PyOrchestrate.agent import (
    AsyncThreadAgent,
    BaseProcessAgent,
    CapabilityError,
    ServiceError,
    capability,
)

PROCESSES = 4
IMAGES = 40
BROKEN = 17
SIDE = 1024  # pixels of an image, which is a square in shades of gray
SCALE = 2  # how many times smaller it gets
HEADER = "P5\n{side} {side}\n255\n"  # of a PGM file, which image viewers open


class Converter(BaseProcessAgent):
    """Makes one image smaller at a time."""

    def execute(self) -> None:
        self.wait_for_stop()

    # The time the work may take: 30 seconds, if you do not say.
    @capability(description="Make an image smaller.", side_effects=True, timeout=60)
    def convert(self, path: str) -> None:
        source = Path(path)
        header = HEADER.format(side=SIDE).encode()
        image = source.read_bytes()
        if not image.startswith(header):
            raise ServiceError(f"not an image of {SIDE} x {SIDE} pixels")
        small = shrink(image[len(header) :])
        header = HEADER.format(side=SIDE // SCALE).encode()
        source.with_name(f"small-{source.name}").write_bytes(header + small)
        self.logger.info(f"{source.name} converted")


class Thumbnails(AsyncThreadAgent):
    """Hands out the images, and keeps note of those that failed."""

    class Config(AsyncThreadAgent.Config):
        folder: str

    config: Config

    async def setup(self) -> None:
        self.paths = sorted(Path(self.config.folder).glob("photo-*.pgm"))
        self.failed: dict[str, str] = {}
        self.done = 0
        # One call for each process. The others would only wait in line, and an agent
        # can have 16 calls at a time: `service_max_pending` of the orchestrator.
        self.places = asyncio.Semaphore(PROCESSES)

    async def routine(self) -> None:
        async with asyncio.TaskGroup() as group:
            for path in self.paths:
                group.create_task(self.convert(path))

        good = len(self.paths) - len(self.failed)
        print(f"{good} of {len(self.paths)} images converted")
        for name, reason in self.failed.items():
            print(f"{name} failed: {reason}")

    async def convert(self, path: Path) -> None:
        async with self.places:
            try:
                # The time this agent waits for the answer: 5 seconds, if you do not say.
                await self.call_service(
                    "converters", "convert", {"path": str(path)}, timeout=60
                )
            except CapabilityError as error:
                if self.stopping:  # Nothing is wrong with the image.
                    raise
                self.failed[path.name] = str(error)
        self.done += 1
        self.report_progress(100 * self.done / len(self.paths))


def shrink(pixels: bytes) -> bytes:
    """Return the average of each square of SCALE x SCALE pixels."""
    rows = [pixels[start : start + SIDE] for start in range(0, SIDE * SIDE, SIDE)]
    small = bytearray()
    for top in range(0, SIDE, SCALE):
        square = rows[top : top + SCALE]
        for left in range(0, SIDE, SCALE):
            total = sum(sum(row[left : left + SCALE]) for row in square)
            small.append(total // SCALE**2)
    return bytes(small)


def make_images(folder: Path) -> None:
    """Draw some images, and one file that is not an image."""
    shades = bytes(range(256)) * (SIDE // 256 + 1)
    for number in range(IMAGES):
        rows = (shades[y * number % 256 :][:SIDE] for y in range(SIDE))
        image = HEADER.format(side=SIDE).encode() + b"".join(rows)
        if number == BROKEN:
            image = b"nothing to see here"
        (folder / f"photo-{number:02}.pgm").write_bytes(image)


def main() -> None:
    with TemporaryDirectory() as folder:
        make_images(Path(folder))
        # A place for each process, and one for the Job.
        with Orchestrator(
            enable_command_interface=False, max_workers=PROCESSES + 1
        ) as orchestrator:
            orchestrator.apply(
                DeploymentSpec("converters", Converter, replicas=PROCESSES)
            )
            orchestrator.apply_service(ServiceSpec("converters", workload="converters"))
            orchestrator.wait("converters", timeout=30)

            started = perf_counter()
            config = Thumbnails.Config(folder=folder)
            orchestrator.apply(JobSpec("thumbnails", Thumbnails, config=config))
            orchestrator.wait("thumbnails", timeout=120)
            print(f"{perf_counter() - started:.1f} seconds, {PROCESSES} processes")

            # The processes have no end of their own: without this the block would wait
            # for them.
            orchestrator.shutdown()


if __name__ == "__main__":
    main()
