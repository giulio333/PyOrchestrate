import unittest
from unittest.mock import MagicMock

from PyOrchestrate.core.orchestrator.orchestrator import (
    Orchestrator,
    OrchestratorEvent,
    RunMode,
)
from PyOrchestrate import AgentTemplate, JobSpec
from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent

LIFECYCLE = [
    OrchestratorEvent.AGENT_STARTED,
    OrchestratorEvent.AGENT_READY,
    OrchestratorEvent.AGENT_TERMINATED,
]


# Dummy agent to simulate an actual agent instance.
class DummyAgent(BaseProcessAgent):

    class Config(BaseProcessAgent.Config):
        custom_param = "custom_value"

    config: Config

    def execute(self):
        super().execute()


class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        self.orch = Orchestrator(
            config=Orchestrator.Config(
                run_mode=RunMode.STOP_ON_EMPTY,
                enable_command_interface=False,  # Disable ZMQ in tests
            ),
            name="test_orchestrator",
        )
        self.orch.event_bus.event_manager.emit = MagicMock(
            side_effect=self.orch.event_bus.event_manager.emit
        )
        self.orch.memory.add_agent = MagicMock(side_effect=self.orch.memory.add_agent)

    def run_job(self, agent) -> None:
        self.orch.start()
        self.orch.apply(JobSpec("agent1", AgentTemplate(agent)))
        self.orch.join()

    def test_handle_agent_message_events(self):
        """The messages of an agent call who registered for their events.

        In any order: the callbacks run on several threads. The history keeps it.
        """
        called = []
        for event in LIFECYCLE:
            self.orch.register_event(
                event, lambda agent_name, event=event: called.append(event)
            )

        self.run_job(DummyAgent)

        self.assertCountEqual(called, LIFECYCLE)

    def test_routed_agent_events_reach_the_event_store(self):
        """
        Routed lifecycle events must be recorded in history, not only delivered
        to the registered callbacks.
        """
        self.run_job(DummyAgent)

        recorded = [
            record.event_name
            for record in self.orch.event_bus.get_history(agent_name="agent1")
        ]
        lifecycle = [event.value for event in LIFECYCLE]
        self.assertEqual([name for name in recorded if name in lifecycle], lifecycle)

    def test_agent_error_is_recorded_once_with_error_severity(self):
        class Failing(BaseThreadAgent):
            def execute(self):
                super().execute()
                raise RuntimeError("boom")

        self.run_job(Failing)

        (record,) = self.orch.event_bus.get_history(
            agent_name="agent1", event_type=OrchestratorEvent.AGENT_ERROR.value
        )
        self.assertEqual(record.severity, "ERROR")
        self.assertIn("boom", record.data["error_message"])

    # def test_start_call(self):
    #     """
    #     Test the start and termination flow of an agent in the orchestrator.

    #     This test verifies that:
    #     - An agent can be registered with custom configuration
    #     - The agent starts successfully when the orchestrator starts
    #     - The correct sequence of events is emitted (AGENT_STARTED, AGENT_TERMINATED, ALL_AGENTS_TERMINATED)
    #     - The custom configuration is properly applied to the agent
    #     """
    #     entry = self.orch.register_agent(
    #         agent_class=DummyAgent,
    #         name="agent1",
    #         custom_config=DummyAgent.Config(custom_param="custom_value_2"),
    #         custom_plugin=None,
    #         control_events=None,
    #         state_events=None,
    #         event_manager=None,
    #     )
    #     self.orch.start()
    #     self.orch.join()
    #     self.orch.event_manager.emit.assert_has_calls(
    #         [
    #             call(OrchestratorEvent.AGENT_STARTED, agent_name="agent1"),
    #             call(OrchestratorEvent.AGENT_TERMINATED, agent_name="agent1"),
    #             call(OrchestratorEvent.ALL_AGENTS_TERMINATED),
    #         ]
    #     )
    #     self.assertEqual(entry.config.custom_param, "custom_value_2")  # type: ignore


if __name__ == "__main__":
    unittest.main()
