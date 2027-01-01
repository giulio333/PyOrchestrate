from collections.abc import Iterator
import json
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event

import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.agent import BaseThreadAgent
from PyOrchestrate.core.utilities.event import OrchestratorEvent
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandHandler,
    CommandPermissions,
)
from PyOrchestrate.core.workloads.state import RevisionCount
from test.submitting import TEMPORARY, socket_address
from test.test_rollout import Server
from test.test_workload_lifecycle import Finite, wait_for


@pytest.fixture
def engine() -> Iterator[Orchestrator]:
    """A running engine with two replicas of `web` and a finished Job `once`."""
    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        orchestrator = Orchestrator(
            Orchestrator.Config(
                command_zmq_address=socket_address(directory),
                max_workers=3,
                min_ready_time=0.1,
            )
        )
        orchestrator.start()
        try:
            orchestrator.apply(DeploymentSpec("web", AgentTemplate(Server), 2))
            orchestrator.apply(JobSpec("once", AgentTemplate(Finite)))
            wait_for(lambda: orchestrator.workload("web").ready == 2)
            wait_for(lambda: orchestrator.workload("once").result is not None)
            yield orchestrator
        finally:
            orchestrator.shutdown()


def send(engine: Orchestrator, command: str, args: tuple | list = ()) -> dict:
    assert engine.command_interface is not None
    handler = engine.command_interface.command_handler
    return handler.execute_command(command, list(args))


def test_agents_name_their_workload_and_revision(engine):
    for command, name in (("ps", "agent_name"), ("stats", "name")):
        agents = send(engine, command)["agents"]
        assert len({a[name] for a in agents}) == 2
        assert {(a["workload"], a["revision"]) for a in agents} == {("web", 1)}


def test_registration_records_the_workload(engine):
    events = send(engine, "history", [json.dumps({"event_name": "agent_registered"})])[
        "events"
    ]
    job = next(e for e in events if e["data"]["workload"] == "once")
    assert job["data"]["workload_type"] == "job"
    assert job["data"]["revision"] == "1"
    assert job["data"]["workload_id"] == str(engine.workload("once").workload_id)
    web = next(e for e in events if e["data"]["workload"] == "web")
    assert web["data"]["workload_type"] == "deployment"


def test_a_rollout_registers_the_new_revision(engine):
    changed = AgentTemplate(Server, config=Server.Config(value=1))
    engine.apply(DeploymentSpec("web", changed, 2))
    engine.rollout("web")
    wait_for(
        lambda: engine.workload("web").instance_revisions == (RevisionCount(2, 2),)
        and engine.workload("web").ready == 2
    )

    assert {a["revision"] for a in send(engine, "ps")["agents"]} == {2}
    events = send(engine, "history", [json.dumps({"event_name": "agent_registered"})])[
        "events"
    ]
    assert [
        e["data"]["revision"] for e in events if e["data"]["workload"] == "web"
    ] == ["1", "1", "2", "2"]


def test_callbacks_receive_the_same_arguments(engine):
    received: Queue[dict] = Queue()
    engine.register_event(
        OrchestratorEvent.AGENT_REGISTERED, lambda **kwargs: received.put(kwargs)
    )

    engine.apply(JobSpec("later", AgentTemplate(Finite)))

    kwargs = received.get(timeout=5)
    # Every callback also gets the date and time of the emission.
    assert set(kwargs) == {"agent_name", "event_date", "event_time"}
    assert kwargs["agent_name"] == "later"


def test_an_agent_outside_a_workload_names_none(engine):
    engine.lifecycle_manager.register_agent(Finite, "loose")
    for command, name in (("ps", "agent_name"), ("stats", "name")):
        agents = send(engine, command)["agents"]
        loose = next(a for a in agents if a[name] == "loose")
        assert (loose["workload"], loose["revision"]) == (None, None)


WORKLOAD_FIELDS = ("workload", "workload_id", "workload_type", "revision")


class Doomed(BaseThreadAgent):
    """Fails once the test lets it."""

    fail = Event()

    def execute(self):
        super().execute()
        self.fail.wait(8)
        raise RuntimeError("failed late")


def workload_of(event) -> tuple:
    return tuple(event.data.get(field) for field in WORKLOAD_FIELDS)


def test_the_end_of_a_run_names_its_workload():
    Doomed.fail.clear()
    received: Queue = Queue()
    engine = Orchestrator(
        Orchestrator.Config(
            enable_command_interface=False,
            max_workers=3,
            min_ready_time=0.1,
            history_max_events=10,
        )
    )

    def receive(**kwargs) -> None:
        # Callbacks run later, on other threads: the fillers' must not get in.
        if kwargs["agent_name"] in ("doomed", "web"):
            received.put(set(kwargs))

    for event in (OrchestratorEvent.AGENT_ERROR, OrchestratorEvent.AGENT_TERMINATED):
        engine.register_event(event, receive)
    engine.start()

    def recorded(name: str) -> list:
        return engine.event_bus.get_history(event_type=name, limit=100)

    def ends(name: str, workload: str) -> list:
        # The only instance of a workload is named after it.
        return [e for e in recorded(name) if e.agent == workload]

    try:
        web = engine.apply(DeploymentSpec("web", AgentTemplate(Server), 1))
        job = engine.apply(JobSpec("doomed", AgentTemplate(Doomed)))
        wait_for(lambda: engine.workload("web").ready == 1)
        for number in range(5):
            name = f"filler{number}"
            engine.apply(JobSpec(name, AgentTemplate(Finite)))
            wait_for(lambda: ends("agent_terminated", name))
        assert not ends("agent_registered", "doomed")
        assert not ends("agent_registered", "web")

        Doomed.fail.set()
        wait_for(lambda: ends("agent_terminated", "doomed"))
        expected = ("doomed", str(job.workload_id), "job", "1")
        (ended,) = ends("agent_terminated", "doomed")
        (failed,) = ends("agent_error", "doomed")
        assert workload_of(ended) == workload_of(failed) == expected
        for event in (ended, failed):
            assert {"instance_id", "generation_id", "outcome"} <= set(event.data)

        changed = AgentTemplate(Server, config=Server.Config(value=1))
        engine.apply(DeploymentSpec("web", changed, 1))
        engine.rollout("web")
        wait_for(lambda: ends("agent_terminated", "web"))
        (replaced,) = ends("agent_terminated", "web")
        assert workload_of(replaced) == ("web", str(web.workload_id), "deployment", "1")

        # Callbacks get no new argument.
        base = {"agent_name", "event_date", "event_time"}
        arguments = [received.get(timeout=5) for _ in range(3)]
        assert sorted(arguments, key=len) == [base, base, base | {"error_message"}]
    finally:
        Doomed.fail.set()
        engine.shutdown()


def test_an_entry_is_never_stored_without_its_workload():
    stored: list[tuple] = []

    class Watched(dict):
        def __setitem__(self, name, entry):
            # The values now: the entry itself may be completed later.
            stored.append((entry.workload_name, entry.workload_revision))
            super().__setitem__(name, entry)

    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.memory._agents = Watched()
    engine.start()
    try:
        engine.apply(JobSpec("once", AgentTemplate(Finite)))
        wait_for(lambda: engine.workload("once").result is not None)
    finally:
        engine.shutdown()

    assert stored == [("once", 1)]


def test_workload_commands_publish_same_state():
    engine = Orchestrator(Orchestrator.Config(enable_command_interface=False))
    engine.start()
    try:
        handler = CommandHandler(engine)
        engine.apply(DeploymentSpec("app", AgentTemplate(Finite), 0))
        assert (
            handler.execute_command("scale_workload", ["app", 1])["desired_replicas"]
            == 1
        )
        assert (
            handler.execute_command("workload_status", ["app"])["desired_replicas"] == 1
        )
        handler.execute_command("scale_workload", ["app", 0])
        engine.apply(JobSpec("job", AgentTemplate(Finite)))
        assert handler.execute_command("cancel_job", ["job"])["name"] == "job"
        for command, args, code in [
            ("scale_workload", ["app", True], 400),
            ("scale_workload", ["missing", 0], 404),
            ("cancel_job", ["app"], 409),
        ]:
            with pytest.raises(CommandException) as error:
                handler.execute_command(command, args)
            assert error.value.code == code
        assert engine.workload("app").desired_replicas == 0
        engine.stop()
        with pytest.raises(CommandException) as error:
            handler.execute_command("scale_workload", ["app", 0])
        assert error.value.code == 409
    finally:
        engine.shutdown()


def test_run_job_runs_an_ended_job_again(engine):
    first = send(engine, "workload_status", ["once"])
    assert first["result"] == "succeeded"

    second = send(engine, "run_job", ["once"])

    assert second.keys() == first.keys()
    assert second["name"] == "once"
    assert second["workload_id"] != first["workload_id"]
    wait_for(lambda: engine.workload("once").result is not None)
    assert str(engine.workload("once").workload_id) == second["workload_id"]


def test_a_job_that_never_ran_is_told_apart_and_run(engine):
    engine.apply(JobSpec("idle", Finite, start="manual"))
    idle = send(engine, "workload_status", ["idle"])
    assert (idle["start"], idle["runs_started"], idle["result"]) == ("manual", 0, None)
    assert idle["edited_since_run"] is False
    run = send(engine, "run_job", ["idle"])
    assert run["runs_started"] == 1
    assert run["workload_id"] != idle["workload_id"]


def test_run_job_says_why_it_is_refused(engine):
    from PyOrchestrate import ConfigMapRef, ConfigMapSpec

    # The one free slot of three is taken, so the last Job waits.
    engine.apply(JobSpec("busy", AgentTemplate(Server)))
    engine.apply(JobSpec("waiting", AgentTemplate(Finite)))
    engine.apply_config_map(ConfigMapSpec("site", {"value": 1}))
    refs = {"value": ConfigMapRef("site", "value")}
    engine.apply(JobSpec("lost", AgentTemplate(Server, config_refs=refs)))
    engine.cancel("lost")
    wait_for(lambda: engine.workload("lost").result is not None)
    engine.remove_config_map("site")

    for args, code, reason in [
        (["busy"], 409, "'busy' has not ended"),
        (["waiting"], 409, "'waiting' has not ended"),
        (["web"], 409, "'web' is not a Job"),
        (["missing"], 404, "Unknown workload 'missing'"),
        (["lost"], 409, "ConfigMap 'site' key 'value': ConfigMap does not exist"),
        ([], 400, "Invalid arguments"),
        (["once", "again"], 400, "Invalid arguments"),
        ([1], 400, "Invalid arguments"),
    ]:
        with pytest.raises(CommandException, match=reason) as error:
            send(engine, "run_job", args)
        assert error.value.code == code, args
    engine.stop()
    with pytest.raises(CommandException) as error:
        send(engine, "run_job", ["once"])
    assert error.value.code == 409


def test_run_job_has_a_permission_of_its_own(engine):
    allowed = {
        name: "run_job" in CommandPermissions.get_preset(name)
        for name in ("development", "production", "read_only", "monitoring")
    }
    assert allowed == {
        "development": True,
        "production": False,
        "read_only": False,
        "monitoring": False,
    }
    assert "run_job" in CommandHandler(engine).permissions.of("cli")
    for commands in ("production", {"cancel_job"}):
        with pytest.raises(CommandException, match="not allowed") as error:
            CommandHandler(engine, commands).execute_command("run_job", ["once"])
        assert error.value.code == 403
    handler = CommandHandler(engine, {"run_job"})
    assert handler.execute_command("run_job", ["once"])["name"] == "once"


def test_workload_readers_publish_the_same_revision_metadata(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("mcp")

    from fastapi.testclient import TestClient

    from PyOrchestrate import ConfigMapRef, ConfigMapSpec
    from PyOrchestrate.mcp_server import create_server
    from PyOrchestrate.web_interface.server import WebServerConfig, create_app
    from test.test_cli import Worker, _run_cli
    from test.test_mcp_server import call
    from test.test_workload_lifecycle import wait_for

    class GatedWorker(Worker):
        class Config(Worker.Config):
            label: str = ""

    with TemporaryDirectory(prefix="pyo-", dir=TEMPORARY) as directory:
        address = socket_address(directory)
        engine = Orchestrator(
            Orchestrator.Config(command_zmq_address=address, max_workers=1)
        )
        engine.start()
        try:
            spec = AgentTemplate(
                GatedWorker, config_refs={"label": ConfigMapRef("defaults", "label")}
            )
            engine.apply_config_map(ConfigMapSpec("defaults", {"label": "first-value"}))
            engine.apply(DeploymentSpec("app", spec, 1))
            # Every reader below is compared with one snapshot, so the instance has
            # to settle first: active precedes ready.
            wait_for(lambda: engine.workload("app").ready == 1)
            engine.apply_config_map(
                ConfigMapSpec("defaults", {"label": "second-value"})
            )
            snapshot = engine.apply(DeploymentSpec("app", spec, 2))
            assert (snapshot.spec_version, snapshot.template_revision) == (2, 2)
            assert snapshot.instance_revisions == (
                RevisionCount(1, 1),
                RevisionCount(2, 1),
            )
            assert snapshot.queued == 1

            handler = CommandHandler(engine)
            status = handler.execute_command("workload_status", ["app"])
            assert status["spec_version"] == status["template_revision"] == 2
            assert status["instance_revisions"] == [
                {"revision": 1, "instances": 1},
                {"revision": 2, "instances": 1},
            ]
            assert handler.execute_command("list_workloads", []) == {
                "workloads": [status]
            }
            for text in ("first-value", "second-value", "defaults"):
                assert text not in json.dumps(status)
            for command in ("apply", "apply_config_map"):
                with pytest.raises(CommandException):
                    handler.execute_command(command, [])

            for command, args, expected in (
                ("workload-status", ["app"], status),
                ("workloads", [], {"workloads": [status]}),
            ):
                cli = _run_cli(
                    command,
                    *args,
                    "--socket",
                    address,
                    "--format",
                    "json",
                    cwd=tmp_path,
                )
                assert cli.returncode == 0, cli.stderr
                assert json.loads(cli.stdout) == expected

            app = create_app(WebServerConfig(socket_path=address))
            with TestClient(app, base_url="http://localhost") as web:
                assert web.get("/api/workloads/app").json()["data"] == status
                assert web.get("/api/workloads?format=json").json()["data"] == {
                    "workloads": [status]
                }

            mcp = create_server(address)
            assert call(mcp, "workload_status", {"name": "app"}) == status
            assert call(mcp, "list_workloads", {}) == {"workloads": [status]}
        finally:
            engine.shutdown()
