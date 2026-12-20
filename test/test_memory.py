import unittest
from PyOrchestrate.core.orchestrator.memory import OMemory
from PyOrchestrate.core.agent.base_agent import BaseThreadAgent


class DummyAgent(BaseThreadAgent):
    def execute(self):
        super().execute()


class TestOMemoryEventLogging(unittest.TestCase):
    def test_event_logging(self):
        memory = OMemory()
        entry = memory.add_agent(DummyAgent, "agent1")
        entry._initialize_instance()
        entry._start_instance()
        entry._join_instance()
        events = memory.get_agent_stats("agent1")
        self.assertEqual(len(events), 2)
        self.assertEqual([e["event"] for e in events], ["start", "join"])


class TestUninitializedEntry(unittest.TestCase):
    """An entry only has an instance once a startup attempt built one."""

    def test_instance_raises_a_real_exception(self):
        """The guard was an assert, which python -O strips."""
        memory = OMemory()
        entry = memory.add_agent(DummyAgent, "registered")

        with self.assertRaises(RuntimeError):
            entry.instance


if __name__ == "__main__":
    unittest.main()
