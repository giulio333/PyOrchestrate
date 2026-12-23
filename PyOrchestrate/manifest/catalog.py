"""Describe the agent classes a manifest may name, for a form to offer them."""

from collections.abc import Mapping
from functools import lru_cache

from PyOrchestrate.core.agent.base_agent import AgentProtocol
from PyOrchestrate.core.capabilities import collect_capabilities
from PyOrchestrate.core.workloads.spec import bindable_fields

_SCALARS = {bool: "boolean", int: "integer", float: "float", str: "string"}


@lru_cache(maxsize=None)
def _settings(agent: type[AgentProtocol]) -> Mapping[str, str]:
    # Kept, because finding them builds the agent's Config, which is user code.
    return {
        field: _SCALARS.get(annotation, "yaml")
        for field, annotation in bindable_fields(getattr(agent, "Config")).items()
    }


def describe_agents(
    agents: Mapping[str, type[AgentProtocol]],
) -> dict[str, dict[str, dict]]:
    """List the settings and the capabilities of each agent class.

    Class defaults are left out: they may hold a secret read at import time.

    Args:
        agents: The agent classes by the name a manifest uses.

    Returns:
        For each name, ``config`` with the type of every field plain data may
        set (``boolean``, ``integer``, ``float``, ``string``, or ``yaml`` for any
        other), and ``capabilities`` with whether each one has side effects.
    """
    return {
        name: {
            "config": dict(_settings(agent)),
            "capabilities": {
                capability: spec.side_effects
                for capability, spec in collect_capabilities(agent).items()
            },
        }
        for name, agent in agents.items()
    }
