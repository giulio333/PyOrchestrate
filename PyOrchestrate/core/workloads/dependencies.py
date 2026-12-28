"""What a workload waits for before it starts, decided without side effects."""

from collections.abc import Mapping, Sequence

from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.workloads.spec import JobSpec
from PyOrchestrate.core.workloads.state import UnmetDependency, WorkloadState


def _missing(state: WorkloadState | None) -> str | None:
    """Tell why a workload cannot be relied on yet, or None if it can."""
    if state is None:
        return "does not exist"
    if state.removing:
        return "is being removed"
    if not isinstance(state.prepared.spec, JobSpec):
        serving = any(
            item.ready and item.active and not item.stopping
            for item in state.instances.values()
        )
        return None if serving else "is not ready"
    if state.succeeded:
        return None
    if state.run is None:
        return "has not been run"
    if state.run.result is None:
        return "has not ended"
    cancelled = state.run.result is OutcomeKind.CANCELLED
    return "was cancelled" if cancelled else "failed"


def unmet_dependencies(
    state: WorkloadState, states: Mapping[str, WorkloadState]
) -> tuple[UnmetDependency, ...]:
    """Return what a workload has to wait for, in the order it was written."""
    return tuple(
        UnmetDependency(name, reason)
        for name in state.prepared.spec.depends_on
        if (reason := _missing(states.get(name))) is not None
    )


def hopeless_dependency(
    state: WorkloadState, states: Mapping[str, WorkloadState]
) -> UnmetDependency | None:
    """Return the first Job a workload waits for that ended without ever succeeding.

    Nothing but a person who runs it again can make it succeed.
    """
    for unmet in unmet_dependencies(state, states):
        other = states.get(unmet.name)
        if (
            other is not None
            and not other.removing
            and other.run is not None
            and other.run.result is not None
        ):
            return unmet
    return None


def find_cycle(name: str, graph: Mapping[str, Sequence[str]]) -> tuple[str, ...] | None:
    """Return the names from a workload back to itself, or None.

    Args:
        name: The workload to start from.
        graph: What each workload depends on. A name without an entry depends on
            nothing.
    """
    came_from: dict[str, str] = {}
    to_visit = [name]
    while to_visit:
        current = to_visit.pop()
        for needed in graph.get(current, ()):
            if needed == name:
                path = [name, current]
                while path[-1] != name:
                    path.append(came_from[path[-1]])
                return tuple(reversed(path))
            if needed not in came_from:
                came_from[needed] = current
                to_visit.append(needed)
    return None


def describe_cycle(cycle: Sequence[str]) -> str:
    return f"depends_on forms a cycle: {' -> '.join(cycle)}"
