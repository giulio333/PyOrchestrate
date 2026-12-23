import unittest
from PyOrchestrate.core.orchestrator.memory import OMemory
from PyOrchestrate.core.agent.base_agent import BaseThreadAgent


class DummyAgent(BaseThreadAgent):
    def execute(self):
        super().execute()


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
