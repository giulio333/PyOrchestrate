"""Stopping a process agent whose orchestrator has died."""

from __future__ import annotations

import multiprocessing
from multiprocessing.process import BaseProcess
import os
from threading import TIMEOUT_MAX, Thread, Timer
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # base_agent imports this module: a runtime import here would be a cycle.
    from PyOrchestrate.core.agent.base_agent import BaseAgent

_CHECK_INTERVAL = 1.0
"""Seconds between two looks at the parent of a forked agent."""


def watch_parent(agent: BaseAgent, stop_timeout: float) -> None:
    """Stop an agent when the process that started its own ends.

    The agent is asked to stop, as the orchestrator would have done, and its process
    is ended if it is still there after ``stop_timeout``: nobody else would do it.

    Args:
        agent: The agent that this process runs.
        stop_timeout: Seconds it has to stop.
    """
    parent = multiprocessing.parent_process()
    if parent is None:  # Its run() was called, with no process of its own.
        return
    Thread(
        target=_stop_without,
        args=(parent, agent, stop_timeout),
        name="ParentWatch",
        daemon=True,
    ).start()


def _stop_without(parent: BaseProcess, agent: BaseAgent, stop_timeout: float) -> None:
    _wait_for_the_end_of(parent)
    agent.control_events.stop_event.set()
    # Not cancelled when run() returns: a thread or a child may still hold the process.
    end = Timer(min(stop_timeout, TIMEOUT_MAX), os._exit, (1,))
    end.daemon = True
    end.start()
    # Last: an agent that is stuck may hold a lock of the logger.
    agent.logger.warning(
        f"[{agent.name}] The orchestrator ended without a shutdown: stopping."
    )


def _wait_for_the_end_of(parent: BaseProcess) -> None:
    if multiprocessing.get_start_method() != "fork":
        parent.join()
        return
    # join() waits for a pipe to close, and the agents forked later hold a copy of it.
    # An orphan gets another parent, whatever its siblings do.
    while parent.is_alive() and os.getppid() == parent.pid:
        parent.join(_CHECK_INTERVAL)
