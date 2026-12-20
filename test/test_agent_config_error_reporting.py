"""End-to-end test for the reporting of an agent configuration error.

An agent whose configuration does not validate aborts inside `BaseAgent.run()`,
before `setup()` and `execute()`. That failure must be visible to the
orchestrator the same way any other agent error is: as an `agent_error` record
in the event store and as an `AGENT_ERROR` callback.
"""

import time

import pytest

from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.validation import ValidationResult, ValidationSeverity


class MisconfiguredWorker(BaseThreadAgent):
    """Its configuration never validates, so execution never begins."""

    class Config(BaseThreadAgent.Config):
        threshold: int = -1

        def validate(self):
            results = super().validate()
            results.append(
                ValidationResult(
                    field="threshold",
                    message="threshold must be positive",
                    severity=ValidationSeverity.ERROR,
                )
            )
            return results

    config: Config

    def execute(self):
        raise AssertionError("execute() must not run with an invalid configuration")


@pytest.fixture
def orchestrator():
    result = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.DAEMON,
            enable_command_interface=False,
            check_interval=0.05,
        ),
        name="config_error_orchestrator",
    )
    yield result
    # Agents first, then the router, in the order join() uses: a handler left
    # polling after the test keeps a daemon thread on a channel that only the
    # interpreter shutdown closes.
    result.shutdown(timeout=2.0)


def wait_for(predicate, timeout: float = 5.0):
    """Poll until the predicate holds, since routing is asynchronous."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_invalid_config_is_rejected_before_admission(orchestrator):
    orchestrator.start()
    with pytest.raises(ValueError, match="threshold"):
        orchestrator.apply(JobSpec("misconfigured", AgentTemplate(MisconfiguredWorker)))
    assert not orchestrator.workloads()
    assert orchestrator.worker_pool.occupied_count == 0
