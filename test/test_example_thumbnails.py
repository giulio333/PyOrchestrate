"""Runs examples/single_file/services/example_thumbnails.py as its docstring says."""

import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType
from typing import Any

import pytest

from PyOrchestrate import JobSpec
from test.test_internal_service import running_engine
from test.test_workload_lifecycle import wait_for

pytestmark = pytest.mark.slow

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "single_file" / "services" / "example_thumbnails.py"


def test_the_images_are_shared_and_the_broken_one_is_named(tmp_path):
    result = subprocess.run(
        [sys.executable, str(EXAMPLE)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    good, broken, spent = result.stdout.splitlines()
    assert good == "39 of 40 images converted"
    assert broken == "photo-17.pgm failed: not an image of 1024 x 1024 pixels"
    assert spent.endswith("seconds, 4 processes")
    told = re.findall(r"(converters\S*) .*photo-\d\d\.pgm converted", result.stderr)
    assert len(told) == 39 and len(set(told)) > 1


def load_example() -> ModuleType:
    spec = importlib.util.spec_from_file_location("example_thumbnails", EXAMPLE)
    assert spec is not None and spec.loader is not None
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    return example


def test_a_stop_is_not_told_as_a_failure_of_the_images(tmp_path):
    """From the stop on, every call is refused at once."""
    example, left = load_example(), []

    class Stopped(example.Thumbnails):
        async def call_service(self, *args: Any, **options: Any) -> Any:
            self.control_events.stop_event.set()
            return await super().call_service(*args, **options)

        async def on_close(self) -> None:
            left.append((self.done, self.failed))

    for number in range(100):
        (tmp_path / f"photo-{number:03}.pgm").touch()
    config = Stopped.Config(folder=str(tmp_path))
    with running_engine() as engine:
        engine.apply(JobSpec("thumbnails", Stopped, config=config))
        wait_for(lambda: left)

    assert left == [(0, {})]


def test_an_image_keeps_its_shades():
    example = load_example()
    half = example.SIDE // 2
    small = example.shrink((bytes([10]) * half + bytes([200]) * half) * example.SIDE)

    side = example.SIDE // example.SCALE
    assert small == (bytes([10]) * (side // 2) + bytes([200]) * (side // 2)) * side
