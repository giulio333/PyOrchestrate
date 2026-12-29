import unittest
from unittest.mock import MagicMock, patch
from datetime import datetime
import time

import pytest

from PyOrchestrate.core.agent import BaseProcessAgent, BaseThreadAgent
from PyOrchestrate.core.agent.base_agent import BaseAgent
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.messages import (
    AgentClosing,
    AgentReady,
    AgentStarted,
    Heartbeat,
)
from PyOrchestrate.core.utilities.messaging import ServiceMessage
from PyOrchestrate.core.utilities.validation import (
    ConfigValidationError,
    ValidationPolicy,
    check,
)

from PyOrchestrate.core.base.utilities import LoggerConfig


class TestBaseAgentConfig(unittest.TestCase):
    def test_default_values(self):
        """Test default configuration values"""
        config = BaseAgent.Config()
        self.assertEqual(config.logger_config, LoggerConfig())

    def test_custom_values(self):
        """Test custom configuration values"""
        custom_logger_config = LoggerConfig(level="DEBUG")
        custom_value = "custom_value"
        config = BaseAgent.Config(
            logger_config=custom_logger_config, custom_value=custom_value
        )
        self.assertEqual(config.logger_config, custom_logger_config)
        self.assertEqual(config.custom_value, custom_value)


class TestBaseAgent(unittest.TestCase):

    class MyBaseAgent(BaseAgent):

        class Config(BaseAgent.Config):
            logger_config = LoggerConfig(level="DEBUG")
            custom_value = "custom_value"
            validation_policy = ValidationPolicy()

            @check("custom_value", "custom_value must be a string.")
            def custom_value_is_text(self) -> bool:
                return isinstance(self.custom_value, str)

        def execute(self):
            super().execute()

    def setUp(self):

        # Mock
        self.state_events = BaseAgent.StateEvents(MagicMock(), MagicMock(), MagicMock())
        self.control_events = BaseAgent.ControlEvents(
            MagicMock(), MagicMock(), MagicMock()
        )
        self.link = MagicMock()

        # Create test config
        self.config = BaseAgent.Config()
        # Create test plugin
        self.plugin = BaseAgent.Plugin()

        # Initialize test agent object
        self.agent = self.MyBaseAgent(
            name="test_base_agent",
            config=self.config,
            plugin=self.plugin,
            a_type="process",
            state_events=self.state_events,
            control_events=self.control_events,
            custom_attr="custom_value",
            link=self.link,
        )

    def test_initialization(self):
        """Test agent initialization"""

        # Check agent attributes
        self.assertEqual(self.agent.name, "test_base_agent")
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

    def test_initialization_with_default_name(self):
        """Test agent initialization with default name"""
        agent = self.MyBaseAgent(
            name=None,
            config=self.config,
            plugin=self.plugin,
            a_type="process",
            state_events=self.state_events,
            control_events=self.control_events,
            link=self.link,
        )
        self.assertEqual(agent.name, "MyBaseAgent")

    def test_initialization_with_custom_config(self):
        """Test agent initialization with custom configuration"""
        custom_config = BaseAgent.Config(
            logger_config=LoggerConfig(level="WARNING", filename="test.log")
        )

        agent = self.MyBaseAgent(
            name="test_agent",
            config=custom_config,
            plugin=self.plugin,
            a_type="process",
            state_events=self.state_events,
            control_events=self.control_events,
            link=self.link,
        )
        self.assertEqual(agent.config.logger_config.level, "WARNING")
        self.assertEqual(agent.config.logger_config.filename, "test.log")

    def test_stop(self):
        """Test stop method"""
        self.agent.logger = MagicMock()
        self.agent.on_stop = MagicMock()
        self.agent.stop()
        self.control_events.stop_event.set.assert_called_once()
        self.agent.on_stop.assert_called_once()

    def test_validate_config_success(self):
        """Test successful config validation"""
        self.agent.logger = MagicMock()
        self.config._validate = MagicMock()
        self.agent.validate_config()
        self.config._validate.assert_called_once()

    def test_validate_config_propagates_config_validation_error(self):
        """Test that ConfigValidationError from config._validate is propagated"""

        self.agent.logger = MagicMock()
        fake_error = ConfigValidationError("validation failed", [])
        self.config._validate = MagicMock(side_effect=fake_error)
        with self.assertRaises(ConfigValidationError) as cm:
            self.agent.validate_config()
        # Ensure the same exception instance is raised
        self.assertIs(cm.exception, fake_error)
        # Logger should have been called to report the validation failure
        self.agent.logger.error.assert_called()

    def test_setup(self):
        """Test setup method"""
        self.agent.logger = MagicMock()
        self.agent.setup()
        self.control_events.setup_event.wait.assert_called_once()

    def test_execute(self):
        """Test execute method"""
        self.agent.logger = MagicMock()
        self.agent.execute()
        self.control_events.execute_event.wait.assert_called_once()

    def test_run_lifecycle(self):
        """Test complete run lifecycle"""
        self.agent.setup = MagicMock()
        self.agent.execute = MagicMock()
        self.agent.validate_config = MagicMock()  # type: ignore

        self.agent.run()

        self.agent.setup.assert_called_once()
        self.agent.execute.assert_called_once()
        self.agent.validate_config.assert_called_once()
        self.state_events.ready_event.set.assert_called_once()
        self.state_events.close_event.set.assert_called_once()

    def test_run_with_exception(self):
        """A failure is the outcome of the attempt, told once and not as a message."""
        self.agent.execute = MagicMock(side_effect=Exception("Test error"))
        writer = self.agent._outcome_writer = MagicMock()

        self.agent.run()

        self.state_events.close_event.set.assert_called_once()
        writer.publish.assert_called_once()
        (outcome,) = writer.publish.call_args.args
        self.assertEqual(outcome.kind, OutcomeKind.FAILED)
        self.assertIn("Test error", outcome.reason)
        self.assertEqual(self.sent(), [AgentStarted(), AgentReady(), AgentClosing()])

    def test_on_stop_is_called(self):
        """Test on_stop method is called during stop."""
        self.agent.logger = MagicMock()
        self.agent.on_stop = MagicMock()
        self.agent.stop()
        self.agent.on_stop.assert_called_once()

    def test_on_close_is_called(self):
        """Test on_close method is called during run."""
        self.agent.logger = MagicMock()
        self.agent.on_close = MagicMock()
        self.agent.run()
        self.agent.on_close.assert_called_once()

    @patch.object(BaseAgent, "_info")
    def test_info_is_called_during_run(self, mock_info):
        """Test _info method is called during run."""
        self.agent.logger = MagicMock()
        self.agent.run()
        mock_info.assert_called_once()

    def test_run_with_missing_events(self):
        """Test run method with missing events."""
        agent_missing = self.MyBaseAgent(
            name="test_agent_missing_events",
            config=self.config,
            plugin=self.plugin,
            a_type="process",
            control_events=None,  # type: ignore
            state_events=None,  # type: ignore
            link=self.link,
        )
        agent_missing.logger = MagicMock()

        agent_missing.run()

        agent_missing.logger.exception.assert_not_called()

    def test_run_with_exception_in_setup(self):
        """Test run method con eccezione in setup."""
        self.agent.setup = MagicMock(side_effect=Exception("Test setup error"))

        self.agent.run()
        self.state_events.close_event.set.assert_called_once()

    def test_messages_sent_during_run(self):
        """Test the messages that go to the orchestrator during run."""
        self.agent.logger = MagicMock()
        self.agent.run()

        self.assertEqual(self.sent(), [AgentStarted(), AgentReady(), AgentClosing()])

    def test_send_message_leaves_the_message_as_it_is(self):
        """Who sends it, the line knows: nothing is added."""
        self.agent.generation_id = 7
        message = Heartbeat()

        self.agent.send_message(message)

        self.link.send.assert_called_once_with(message)
        self.assertEqual(vars(message), {})

    def sent(self) -> list[object]:
        return [sent.args[0] for sent in self.link.send.call_args_list]


class TestServiceMessage(unittest.TestCase):
    """Test cases for ServiceMessage functionality."""

    def test_service_message_creation(self):
        """Test creating a ServiceMessage with the required fields."""
        timestamp = datetime.fromtimestamp(time.time())
        message = ServiceMessage(
            sender="test_agent",
            type="COMMAND",
            payload={"command": "ps", "args": []},
            timestamp=timestamp,
        )

        self.assertEqual(message.sender, "test_agent")
        self.assertEqual(message.type, "COMMAND")
        self.assertEqual(message.payload, {"command": "ps", "args": []})
        self.assertEqual(message.timestamp, timestamp)


@pytest.mark.parametrize("replaced", ["msg_channel", "capability_channel"])
@pytest.mark.parametrize("flavour", [BaseProcessAgent, BaseThreadAgent])
def test_channel_in_place_of_the_link_is_refused(flavour, replaced):
    class WithItsOwnInit(flavour):
        def __init__(self, **kwargs):
            super().__init__(**{replaced: None}, **kwargs)

        def execute(self):
            super().execute()

    with pytest.raises(TypeError, match=f"WithItsOwnInit got '{replaced}'.*'link'"):
        WithItsOwnInit(name="old")


class TestAgentWithItsOwnSendMessage(unittest.TestCase):
    """An agent can look at what it sends."""

    class TestAgent(BaseAgent):
        """Keeps its messages."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.sent_messages = []

        def send_message(self, message):
            """Override to capture sent messages."""
            self.sent_messages.append(message)

        def execute(self):
            return super().execute()

    def setUp(self):
        # Mock
        self.state_events = BaseAgent.StateEvents(MagicMock(), MagicMock(), MagicMock())
        self.control_events = BaseAgent.ControlEvents(
            MagicMock(), MagicMock(), MagicMock()
        )
        self.link = MagicMock()

        # Create test config
        self.config = BaseAgent.Config()
        # Create test plugin
        self.plugin = BaseAgent.Plugin()

        # Initialize test agent object
        self.agent = self.TestAgent(
            name="test_service_agent",
            config=self.config,
            plugin=self.plugin,
            a_type="process",
            state_events=self.state_events,
            control_events=self.control_events,
            link=self.link,
        )
        self.agent.logger = MagicMock()

    def test_every_message_goes_through_send_message(self):
        self.agent.execute = lambda: self.agent.send_message(Heartbeat())

        self.agent.run()

        self.assertEqual(
            self.agent.sent_messages,
            [AgentStarted(), AgentReady(), Heartbeat(), AgentClosing()],
        )
        self.link.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
