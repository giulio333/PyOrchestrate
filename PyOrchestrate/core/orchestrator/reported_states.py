"""The last state each replica reported with ``BaseAgent.report_state``."""

from collections.abc import Mapping, Set
from dataclasses import dataclass, replace
from threading import Lock
from types import MappingProxyType
from typing import Any
from uuid import UUID

from PyOrchestrate.core.agent.state_reports import StateField, StateReport
from PyOrchestrate.core.attempt import AttemptKey


@dataclass(frozen=True)
class ReportedState:
    """What an attempt of a replica said last with ``report_state()``."""

    workload: str
    agent: str
    attempt: int
    """The number of the attempt, as in ``BaseAgent.runtime``."""
    ended: bool
    """Whether the attempt is over: the state is the last it left."""
    at: float
    """When it was reported, in seconds since the epoch."""
    fields: tuple[StateField, ...]
    """What the values are, in the order of the dataclass."""
    values: Mapping[str, str | int | float | bool | None]
    """The value of each field, by name."""

    def to_dict(self) -> dict[str, Any]:
        """Return the form that the ``reported_state`` command sends."""
        return {
            "workload": self.workload,
            "agent": self.agent,
            "attempt": self.attempt,
            "ended": self.ended,
            "at": self.at,
            "fields": [
                {
                    "name": item.name,
                    "schema": item.schema,
                    "description": item.description,
                }
                for item in self.fields
            ],
            "values": dict(self.values),
        }


@dataclass(frozen=True)
class _Replica:
    """The last attempt of an instance, whether it reported something or not."""

    workload: str
    agent: str
    generation: int
    ended: bool = False
    report: StateReport | None = None


class ReportedStates:
    """Keeps one state for each instance, the one of its last attempt."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._replicas: dict[UUID, _Replica] = {}

    def launched(self, key: AttemptKey, workload: str, agent: str) -> None:
        """Forget what the attempt before said: another one starts."""
        with self._lock:
            self._replicas[key.instance_id] = _Replica(workload, agent, key.generation)

    def report(self, key: AttemptKey, report: StateReport) -> None:
        """Take note of a state, unless it comes from an attempt that is not the last."""
        self._update(key, report=report)

    def ended(self, key: AttemptKey) -> None:
        """Take note that an attempt is over. Its state stays."""
        self._update(key, ended=True)

    def keep(self, instances: Set[UUID]) -> None:
        """Forget every instance but these."""
        with self._lock:
            for instance_id in self._replicas.keys() - instances:
                del self._replicas[instance_id]

    def read(self, workload: str | None = None) -> tuple[ReportedState, ...]:
        """Return the states of a workload, or of all of them."""
        with self._lock:
            replicas = tuple(self._replicas.values())
        return tuple(
            ReportedState(
                item.workload,
                item.agent,
                item.generation,
                item.ended,
                item.report.at,
                item.report.fields,
                MappingProxyType(item.report.values),
            )
            for item in replicas
            if item.report is not None and workload in (None, item.workload)
        )

    def _update(self, key: AttemptKey, **changes: Any) -> None:
        with self._lock:
            replica = self._replicas.get(key.instance_id)
            if replica is not None and replica.generation == key.generation:
                self._replicas[key.instance_id] = replace(replica, **changes)
