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
