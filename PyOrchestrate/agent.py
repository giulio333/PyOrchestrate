"""What an agent is written with: the base classes, capabilities and errors.

```python
from PyOrchestrate.agent import PeriodicProcessAgent, capability
```
"""

from typing import TYPE_CHECKING, Any

from PyOrchestrate.core.agent import (
    AsyncAgent,
    AsyncProcessAgent,
    AsyncThreadAgent,
    BaseAgent,
    BaseProcessAgent,
    BaseThreadAgent,
    ConsumerAgent,
    ConsumerProcessAgent,
    ConsumerThreadAgent,
    LoopingAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
    PeriodicAgent,
    PeriodicProcessAgent,
    PeriodicThreadAgent,
    ProgramAgent,
    ProgramProcessAgent,
    ProgramThreadAgent,
)
from PyOrchestrate.core.base.exceptions import NonRecoverableException
from PyOrchestrate.core.capabilities import CapabilityError, ServiceError, capability

if TYPE_CHECKING:
    from PyOrchestrate.core.agent import PoolProcessAgent, PoolThreadAgent

__all__ = [
    "AsyncAgent",
    "AsyncProcessAgent",
    "AsyncThreadAgent",
    "BaseAgent",
    "BaseProcessAgent",
    "BaseThreadAgent",
    "ConsumerAgent",
    "ConsumerProcessAgent",
    "ConsumerThreadAgent",
    "LoopingAgent",
    "LoopingProcessAgent",
    "LoopingThreadAgent",
    "PeriodicAgent",
    "PeriodicProcessAgent",
    "PeriodicThreadAgent",
    "PoolProcessAgent",
    "PoolThreadAgent",
    "ProgramAgent",
    "ProgramProcessAgent",
    "ProgramThreadAgent",
    "capability",
    "CapabilityError",
    "ServiceError",
    "NonRecoverableException",
]


# Hidden from type checkers: they would take any name as valid.
if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load the pool agents on first use: they bring the orchestrator with them."""
        if name in {"PoolProcessAgent", "PoolThreadAgent"}:
            from PyOrchestrate.core import agent

            return getattr(agent, name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
