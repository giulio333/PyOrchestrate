"""What a form is told about the agents a manifest may name."""

import json
from pathlib import Path
from typing import Literal

import pytest

from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.capabilities import capability
from PyOrchestrate.manifest.catalog import describe_agents


class Sample(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        flag: bool = False
        count: int = 1
        ratio: float = 0.5
        label: str = "default-secret"
        tags: list[str] = []
        maybe: str | None = None
        mode: Literal["a", "b"] = "a"
        path: Path = Path("default-secret")
        read_only: int = property(lambda self: 1)  # type: ignore[assignment]
        _private: int = 1

    config: Config

    @capability(description="Read")
    def read(self) -> str:
        return ""

    @capability(description="Stop", side_effects=True)
    def stop(self) -> str:
        return ""


class Unresolved(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        value: "Missing" = 1  # type: ignore[name-defined]  # noqa: F821


def test_catalog_lists_what_a_form_can_set():
    entry = describe_agents({"Sample": Sample})["Sample"]
    expected = {
        "flag": "boolean",
        "count": "integer",
        "ratio": "float",
        "label": "string",
        "tags": "yaml",
        "maybe": "yaml",
        "mode": "yaml",
    }
    assert {name: entry["config"].get(name) for name in expected} == expected
    assert not {"path", "read_only", "_private"} & entry["config"].keys()
    assert entry["capabilities"] == {"read": False, "stop": True}
    # A class default may hold a secret taken from the environment.
    assert "default-secret" not in json.dumps(entry)


class Required(BaseThreadAgent):
    class Config(BaseThreadAgent.Config):
        host: str

        def __init__(self, host, **kwargs):
            super().__init__(**kwargs)
            self.host = host


@pytest.mark.parametrize("agent", [Unresolved, Required])
def test_an_agent_data_cannot_configure_is_still_listed(agent):
    assert describe_agents({"Agent": agent}) == {
        "Agent": {"config": {}, "capabilities": {}}
    }
