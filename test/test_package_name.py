"""The name and the version of the installed package are those of pyproject.toml."""

from pathlib import Path
import tomllib

from PyOrchestrate import __version__
from PyOrchestrate._install import PACKAGE

PROJECT = tomllib.loads(
    (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
)["project"]


def test_the_package_to_install_is_this_one():
    assert PACKAGE == PROJECT["name"]


def test_the_version_is_read_from_the_installed_package():
    # With another name in __init__.py it would be 0.0.0.dev0, with no error.
    assert __version__ == PROJECT["version"]
