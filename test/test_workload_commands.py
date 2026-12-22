import pytest

from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec, Orchestrator
from PyOrchestrate.core.utilities.command_handler import (
    CommandException,
    CommandHandler,
)
from test.test_workload_lifecycle import Finite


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


def test_workload_readers_publish_the_same_revision_metadata(tmp_path):
    import json
    from tempfile import TemporaryDirectory

    pytest.importorskip("fastapi")
    pytest.importorskip("mcp")

    from fastapi.testclient import TestClient

    from PyOrchestrate import ConfigMapRef, ConfigMapSpec, RevisionCount
    from PyOrchestrate.mcp_server import create_server
    from PyOrchestrate.web_interface.server import WebServerConfig, create_app
    from test.test_cli import Worker, _run_cli
    from test.test_mcp_server import call
    from test.test_workload_lifecycle import wait_for

    class GatedWorker(Worker):
        class Config(Worker.Config):
            label: str = ""

    with TemporaryDirectory(prefix="pyo-", dir="/tmp") as directory:
        address = f"ipc://{directory}/command"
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

            with TestClient(create_app(WebServerConfig(socket_path=address))) as web:
                assert web.get("/api/workloads/app").json()["data"] == status
                assert web.get("/api/workloads?format=json").json()["data"] == {
                    "workloads": [status]
                }

            mcp = create_server(address)
            assert call(mcp, "workload_status", {"name": "app"}) == status
            assert call(mcp, "list_workloads", {}) == {"workloads": [status]}
        finally:
            engine.shutdown()
