import multiprocessing
import threading
import time
import unittest
from unittest.mock import MagicMock

import pytest

from PyOrchestrate.core.utilities.event_manager import EventManager
from PyOrchestrate.core.agent.looping_agent import (
    LoopingAgent,
    LoopingProcessAgent,
    LoopingThreadAgent,
)
from PyOrchestrate.core.base.exceptions import RecoverableException
from PyOrchestrate.core.utilities.validation import ConfigValidationError

from PyOrchestrate.core.base.utilities import LoggerConfig


class TestLoopingAgentConfig(unittest.TestCase):
    def test_default_values(self):
        """Test default configuration values"""
        config = LoopingAgent.Config()
        self.assertEqual(config.limit, -1)

    def test_custom_values(self):
        """Test custom configuration values"""
        config = LoopingAgent.Config(limit=10)
        self.assertEqual(config.limit, 10)

    def test_invalid_limit(self):
        """Test validation with invalid limit"""
        config = LoopingAgent.Config(limit=-2)
        with self.assertRaises(ConfigValidationError):
            config._validate()


class TestLoopingAgent(unittest.TestCase):

    class ConcreteLoopingAgent(LoopingAgent):

        def cycle(self):
            pass

        def _info(self):
            super()._info()

    def setUp(self):

        self.event_manager = EventManager()
        self.state_events = LoopingAgent.StateEvents(
            MagicMock(), MagicMock(), MagicMock()
        )
        self.control_events = LoopingAgent.ControlEvents(
            MagicMock(), MagicMock(), MagicMock()
        )
        self.config = LoopingAgent.Config(limit=5)
        self.plugin = LoopingAgent.Plugin()

        # Initialize test agent object
        self.agent = self.ConcreteLoopingAgent(
            name="test_looping_agent",
            config=self.config,
            plugin=self.plugin,
            a_type="process",
            state_events=self.state_events,
            control_events=self.control_events,
            custom_attr="custom_value",
            event_manager=self.event_manager,
        )

    def test_initialization(self):
        """Test agent initialization"""

        # Check agent attributes
        self.assertEqual(self.agent.name, "test_looping_agent")
        self.assertEqual(self.agent.a_type, "process")
        self.assertEqual(self.agent.config, self.config)
        self.assertEqual(self.agent.custom_attr, "custom_value")  # type: ignore

        # Check agent events
        self.assertEqual(self.agent.state_events, self.state_events)
        self.assertEqual(self.agent.control_events, self.control_events)
        self.assertEqual(
            self.agent.state_events.ready_event, self.state_events.ready_event
        )
        self.assertEqual(
            self.agent.state_events.close_event, self.state_events.close_event
        )
        self.assertEqual(
            self.agent.control_events.setup_event, self.control_events.setup_event
        )
        self.assertEqual(
            self.agent.control_events.execute_event, self.control_events.execute_event
        )
        self.assertEqual(
            self.agent.control_events.stop_event, self.control_events.stop_event
        )

        # Default logger configuration
        self.assertEqual(self.agent.config.logger_config, LoggerConfig())

    def test_execute_without_limit(self):
        """Test execute with infinite loop"""
        self.config.limit = -1
        self.agent.safe_cycle = MagicMock()  # type: ignore
        self.control_events.stop_event.is_set.side_effect = [False, False, True]
        self.agent.run()
        self.assertEqual(self.agent.safe_cycle.call_count, 2)

    def test_execute_with_limit_early_stop(self):
        """Test execute with limit but stopped early"""
        self.agent.safe_cycle = MagicMock()  # type: ignore
        self.control_events.stop_event.is_set.side_effect = [False, True]
        self.agent.run()
        self.assertEqual(self.agent.safe_cycle.call_count, 1)

    def test_execute_reaches_limit(self):
        """Test execute reaches limit and logs message"""
        self.agent.safe_cycle = MagicMock()  # type: ignore
        self.control_events.stop_event.is_set.return_value = False
        self.agent.run()
        self.assertEqual(self.agent.safe_cycle.call_count, 5)

    def test_inheritance(self):
        """Test inheritance chain"""
        self.assertIsInstance(self.agent, LoopingAgent)
        self.assertTrue(hasattr(self.agent, "cycle"))
        self.assertTrue(hasattr(self.agent, "_info"))


INTERVAL = 0.1
# The agent measures from just before cycle(), the test inside it: on a busy machine
# the scheduler can come in between.
TOLERANCE = 0.03


class RecordingThread(LoopingThreadAgent):
    """Note when each cycle starts, and take `work` seconds over it."""

    work = 0.0

    def setup(self):
        super().setup()
        self.starts: list[float] = []
        self.cycled = threading.Event()

    def cycle(self):
        super().cycle()
        self.starts.append(time.monotonic())
        self.cycled.set()
        time.sleep(self.work)


class FailingThread(RecordingThread):
    def cycle(self):
        super().cycle()
        raise RecoverableException("try again")


class RecordingProcess(LoopingProcessAgent):
    def cycle(self):
        super().cycle()
        self.sink.put(time.monotonic())


def run_to_the_end(agent):
    agent.start()
    agent.join(10)
    assert not agent.is_alive()


def gaps(starts):
    return [after - before for before, after in zip(starts, starts[1:])]


def test_min_interval_is_off_by_default():
    assert LoopingAgent.Config().min_interval == 0


def test_a_negative_min_interval_is_refused():
    with pytest.raises(ConfigValidationError, match="min_interval"):
        LoopingAgent.Config(min_interval=-0.1)._validate()


@pytest.mark.parametrize("agent_type", [RecordingThread, FailingThread])
def test_min_interval_spaces_the_starts_of_short_cycles(agent_type):
    agent = agent_type(config=agent_type.Config(limit=4, min_interval=INTERVAL))
    run_to_the_end(agent)
    assert len(agent.starts) == 4
    assert min(gaps(agent.starts)) >= INTERVAL - TOLERANCE


def test_min_interval_spaces_the_cycles_of_a_process():
    sink = multiprocessing.Queue()
    agent = RecordingProcess(
        config=RecordingProcess.Config(limit=3, min_interval=INTERVAL), sink=sink
    )
    agent.start()
    starts = [sink.get(timeout=10) for _ in range(3)]
    agent.join(10)
    assert not agent.is_alive()
    assert min(gaps(starts)) >= INTERVAL - TOLERANCE


def test_min_interval_adds_nothing_to_a_longer_cycle(monkeypatch):
    monkeypatch.setattr(RecordingThread, "work", 0.3)
    agent = RecordingThread(config=RecordingThread.Config(limit=4, min_interval=0.25))
    run_to_the_end(agent)
    # Waiting the whole interval on top of the work would make it 0.55.
    assert min(gaps(agent.starts)) < 0.45


def test_a_stop_interrupts_the_wait_between_cycles():
    agent = RecordingThread(config=RecordingThread.Config(min_interval=60))
    agent.start()
    assert agent.state_events.ready_event.wait(5)
    assert agent.cycled.wait(5)
    agent.stop()
    agent.join(5)
    assert not agent.is_alive()
    assert len(agent.starts) == 1


def test_no_wait_follows_the_last_cycle():
    agent = RecordingThread(config=RecordingThread.Config(limit=1, min_interval=60))
    agent.start()
    agent.join(5)
    finished = not agent.is_alive()
    agent.stop()
    assert finished
