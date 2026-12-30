"""Command handler tests against a real orchestrator.

A MagicMock orchestrator answers any attribute, which is exactly how the
handlers kept reading the removed `orchestrator.dependencies` unnoticed. These
tests therefore use a real instance.
"""

from copy import deepcopy
import json
from datetime import datetime
import os
import time

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.orchestrator.orchestrator import Orchestrator, RunMode
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandHandler,
)
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from PyOrchestrate.manifest.compiler import compile_manifest
from PyOrchestrate.manifest.runtime import ManifestRuntime
from test.test_workload_lifecycle import wait_for


class Worker(BaseThreadAgent):
    def execute(self) -> None:
        super().execute()
        self.control_events.stop_event.wait()


@pytest.fixture
def handler():
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.STOP_ON_EMPTY,
            enable_command_interface=False,
        ),
        name="command_orchestrator",
    )
    orchestrator.start()
    orchestrator.apply(DeploymentSpec("consumer", AgentTemplate(Worker), 1))
    orchestrator.apply(DeploymentSpec("producer", AgentTemplate(Worker), 1))
    try:
        wait_for(lambda: all(item.active == 1 for item in orchestrator.workloads()))
        yield CommandHandler(orchestrator)
    finally:
        orchestrator.shutdown()


def test_agent_status_reports_an_unknown_agent_as_not_found(handler):
    """The 404 used to be re-wrapped as `500 Failed to get status for ...`."""
    with pytest.raises(CommandException) as error:
        handler.execute_command("status", ["ghost"])

    assert error.value.code == 404
    assert str(error.value) == "Agent ghost not found"


def test_ps_reports_lifecycle_state_for_registered_agents(handler):
    result = handler.execute_command("ps", [])

    states = {
        agent["agent_name"]: agent["lifecycle_state"] for agent in result["agents"]
    }
    assert states == {"consumer": "running", "producer": "running"}


def test_no_answer_says_that_an_agent_is_in_a_queue(handler):
    """What waits for a slot has no agent yet: a workload counts it, as `queued`."""
    listed = handler.execute_command("ps", [])["agents"]
    measured = handler.execute_command("stats", [])["agents"]
    one = handler.execute_command("status", ["consumer"])

    assert len(listed) == len(measured) == 2
    assert not any("in_queue" in agent for agent in [*listed, *measured, one])


def test_stats_reuses_the_same_process_handle_across_calls(handler):
    pid = os.getpid()

    assert handler._process_for(pid) is handler._process_for(pid)


def test_a_reused_process_handle_measures_cpu_usage(handler):
    pid = os.getpid()
    handler._process_for(pid).cpu_percent()  # first call only sets the baseline

    deadline = time.monotonic() + 0.2
    while time.monotonic() < deadline:  # burn measurable cpu time
        pass

    assert handler._process_for(pid).cpu_percent() > 0


def test_stats_forgets_the_processes_of_agents_that_are_gone(handler):
    handler._process_for(os.getpid())

    handler.execute_command("stats", [])

    assert handler._process_cache == {}


def test_history_with_last_zero_returns_no_events(handler):
    """`--last 0` used to answer with the whole ring buffer."""
    assert handler.execute_command("history", [])["count"] > 0

    result = handler.execute_command("history", [json.dumps({"last": 0})])

    assert result["count"] == 0
    assert result["events"] == []


def test_history_with_a_negative_last_returns_no_events(handler):
    result = handler.execute_command("history", [json.dumps({"last": -5})])

    assert result["count"] == 0


def test_history_stats_count_the_events_kept_in_the_heartbeat_store(handler):
    """Heartbeats are routed to a BucketRingStore and used to be uncounted."""
    for _ in range(3):
        handler.orchestrator.event_bus.emit(
            OrchestratorEvent.AGENT_HEARTBEAT, agent_name="consumer"
        )

    by_type = handler.execute_command("history-stats", [])["statistics"]["by_type"]

    assert by_type[OrchestratorEvent.AGENT_HEARTBEAT.value] == 3
    assert by_type[OrchestratorEvent.AGENT_REGISTERED.value] == 2


class Idle(BaseProcessAgent):
    def execute(self) -> None:
        super().execute()


def test_stats_reports_no_measurements_for_a_process_agent_that_never_started():
    """
    `psutil.Process(None)` is the *current* process.

    An agent whose instance exists but was never started has `pid is None`.
    `stats` handed that None to psutil and reported the orchestrator's own cpu,
    memory and thread count as the agent's, right next to `"pid": None`.
    """
    orchestrator = Orchestrator(
        config=Orchestrator.Config(
            run_mode=RunMode.STOP_ON_EMPTY,
            enable_command_interface=False,
        ),
        name="stats_orchestrator",
    )
    entry = orchestrator.lifecycle_manager.register_agent(Idle, "idle")
    entry._initialize_instance()

    assert entry.is_initialized
    assert entry.instance.pid is None

    stats = CommandHandler(orchestrator).execute_command("stats", [])
    agent = next(item for item in stats["agents"] if item["name"] == "idle")

    assert agent["pid"] is None
    assert agent["cpu_percent"] == "N/A"
    assert agent["memory_mb"] == "N/A"
    assert agent["memory_percent"] == "N/A"
    assert agent["threads"] == "N/A"
    assert agent["uptime"] == "N/A"


@pytest.mark.parametrize(
    "payload, message",
    [
        ("ps", "payload must be an object"),
        ({"command": ["ps"]}, "'command' must be a string"),
        ({"command": "status", "args": 5}, "'args' must be a list"),
    ],
)
def test_a_malformed_request_is_rejected_with_a_validation_error(
    handler, payload, message
):
    """
    The command endpoint is a system boundary: a request of the wrong shape
    used to fail deep in the handler and come back as a Python internal, such
    as ``'str' object has no attribute 'get'`` or ``unhashable type: 'list'``.
    """
    request = ServiceMessage("client", payload, datetime.now())

    response = handler.execute_command_msg(request).payload

    assert response["status"] == "error"
    assert response["code"] == 400
    assert message in response["error"]


MANIFEST = {
    "version": 1,
    "deployments": {"workers": {"agent": "Worker", "replicas": 1}},
}


@pytest.fixture
def manifest_handler():
    """A development handler over an orchestrator started from MANIFEST."""
    agents = {"Worker": Worker}
    manifest = compile_manifest(MANIFEST, agents)
    orchestrator = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    orchestrator.start()
    try:
        for deployment in manifest.deployments:
            orchestrator.apply(deployment)
        orchestrator.manifest_runtime = ManifestRuntime(orchestrator, manifest, agents)
        yield CommandHandler(orchestrator, "development")
    finally:
        orchestrator.shutdown()


def refusal(handler, *args):
    with pytest.raises(CommandException) as error:
        handler.execute_command("apply_manifest", list(args))
    return error.value.code, str(error.value)


def nested(levels):
    value: object = 1
    for _ in range(levels):
        value = {"key": value}
    return value


def test_apply_manifest_reports_the_changes(manifest_handler):
    document = deepcopy(MANIFEST)
    document["deployments"]["workers"]["replicas"] = 2
    change = {
        "kind": "deployment",
        "name": "workers",
        "action": "update",
        "detail": "replicas 1 -> 2",
    }
    for dry_run, generation in ((True, 1), (False, 2)):
        answer = manifest_handler.execute_command(
            "apply_manifest", [document, {"dry_run": dry_run}]
        )
        assert answer == {
            "generation": generation,
            "changes": [change],
            "dry_run": dry_run,
            "jobs": {},
        }
        json.dumps(answer)
    assert manifest_handler.orchestrator.workload("workers").desired_replicas == 2


@pytest.mark.parametrize("preset", ["production", "read_only", "monitoring"])
def test_apply_manifest_needs_the_development_preset(manifest_handler, preset):
    handler = CommandHandler(manifest_handler.orchestrator, preset)
    assert refusal(handler, MANIFEST, {})[0] == 403


def test_apply_manifest_works_on_an_orchestrator_started_from_code(manifest_handler):
    manifest_handler.orchestrator.manifest_runtime = None
    document = deepcopy(MANIFEST)
    document["deployments"]["workers"]["replicas"] = 2
    answer = manifest_handler.execute_command("apply_manifest", [document, {}])
    assert [item["detail"] for item in answer["changes"]] == ["replicas 1 -> 2"]
    assert manifest_handler.orchestrator.workload("workers").desired_replicas == 2


def test_apply_manifest_tells_a_conflict_from_an_invalid_document(manifest_handler):
    other = {"version": 1, "deployments": {"other": {"agent": "Worker", "replicas": 1}}}
    assert refusal(manifest_handler, other, {})[0] == 409
    assert refusal(manifest_handler, MANIFEST, {"expected_generation": 9})[0] == 409
    assert refusal(manifest_handler, MANIFEST, {"expected_instance": "x"})[0] == 409
    assert refusal(manifest_handler, {"version": 2, "deployments": {}}, {})[0] == 400


def test_apply_manifest_takes_the_versions_of_the_jobs_it_gave(manifest_handler):
    document = {**MANIFEST, "jobs": {"job": {"agent": "Worker", "start": "manual"}}}
    preview = manifest_handler.execute_command(
        "apply_manifest", [document, {"dry_run": True}]
    )
    assert preview["jobs"] == {"job": None}
    job = JobSpec("job", AgentTemplate(Worker), start="manual")
    manifest_handler.orchestrator.apply(job)
    code, reason = refusal(manifest_handler, document, {"expected_jobs": {"job": None}})
    assert (code, "these Jobs were" in reason) == (409, True)
    # Without the option, or with the version of now, it is taken over.
    preview = manifest_handler.execute_command(
        "apply_manifest", [document, {"dry_run": True}]
    )
    answer = manifest_handler.execute_command(
        "apply_manifest", [document, {"expected_jobs": preview["jobs"]}]
    )
    assert json.loads(json.dumps(answer))["jobs"] == preview["jobs"]
    assert [item["name"] for item in answer["changes"]] == ["job"]


def test_apply_manifest_after_the_shutdown_is_a_server_error(manifest_handler):
    manifest_handler.orchestrator.shutdown()
    document = deepcopy(MANIFEST)
    document["deployments"]["workers"]["replicas"] = 2
    code, reason = refusal(manifest_handler, document, {})
    assert code == 500
    assert "shutting down" in reason


@pytest.mark.parametrize(
    "args",
    [
        [],
        [MANIFEST],
        [MANIFEST, {}, 1],
        ["text", {}],
        [MANIFEST, None],
        [MANIFEST, {"force": True}],
        [MANIFEST, {"dry_run": 1}],
        [MANIFEST, {"prune": "yes"}],
        [MANIFEST, {"expected_generation": True}],
        [MANIFEST, {"expected_generation": "1"}],
        [MANIFEST, {"expected_instance": 1}],
        [MANIFEST, {"expected_jobs": ["job"]}],
        [MANIFEST, {"expected_jobs": {"job": 1}}],
    ],
)
def test_apply_manifest_rejects_malformed_arguments(manifest_handler, args):
    assert refusal(manifest_handler, *args)[0] == 400


def test_apply_manifest_limits_the_document(manifest_handler):
    code, reason = refusal(manifest_handler, nested(33), {})
    assert code == 400 and "32 levels" in reason
    assert "32 levels" not in refusal(manifest_handler, nested(32), {})[1]
    # {"key":"..."} takes 10 bytes besides the text, and "è" takes two.
    code, reason = refusal(manifest_handler, {"key": "è" * 131068}, {})
    assert code == 400 and "262144 bytes" in reason
    assert "bytes" not in refusal(manifest_handler, {"key": "è" * 131067}, {})[1]


@pytest.mark.parametrize("preset", ["production", "read_only", "monitoring", None])
def test_get_manifest_is_allowed_by_every_preset(manifest_handler, preset):
    handler = CommandHandler(manifest_handler.orchestrator, preset)
    answer = handler.execute_command("get_manifest", [])
    assert json.loads(json.dumps(answer)) == answer
    assert answer["document"]["deployments"] == MANIFEST["deployments"]
    assert answer["generation"] == 1
    assert answer["instance"] == manifest_handler.orchestrator.instance_id
    assert answer["agents"]["Worker"]["capabilities"] == {}
    assert answer["workloads"] == (
        handler.execute_command("list_workloads", [])["workloads"]
    )


@pytest.mark.parametrize("preset", ["production", "development"])
def test_get_manifest_reads_one_job_by_name(manifest_handler, preset):
    engine = manifest_handler.orchestrator
    engine.apply(JobSpec("a job", AgentTemplate(Worker), start="manual"))
    handler = CommandHandler(engine, preset)
    answer = handler.execute_command("get_manifest", ["a job"])
    assert json.loads(json.dumps(answer)) == answer
    entry = {"agent": "Worker", "maxAttempts": 1, "start": "manual"}
    assert answer["job"]["entry"] == entry
    assert "jobs" not in answer["document"]
    assert "job" not in handler.execute_command("get_manifest", [])


@pytest.mark.parametrize(
    "args, code",
    [
        (["none"], 404),
        (["workers"], 404),  # A Deployment.
        (["workers", "workers"], 400),
        ([1], 400),
    ],
)
def test_get_manifest_refuses_what_is_no_job(manifest_handler, args, code):
    with pytest.raises(CommandException) as error:
        manifest_handler.execute_command("get_manifest", args)
    assert error.value.code == code
