"""
Tests for PoolAgent.

They cover the inner orchestrator built by ``PoolAgent.setup()``: how it is
configured, and how the entries of ``agents_entry`` are registered on it.
"""

import threading
import time
import unittest
import pytest

from PyOrchestrate.core.agent.looping_agent import LoopingThreadAgent
from PyOrchestrate.core.agent.pool_agent import PoolThreadAgent
from PyOrchestrate import AgentTemplate, DeploymentSpec, JobSpec
from PyOrchestrate.core.attempt import OutcomeKind
from PyOrchestrate.core.orchestrator.orchestrator import OrchestratorConfig
from PyOrchestrate.core.utilities.validation import ConfigValidationError


class ChildAgent(LoopingThreadAgent):
    """Thread agent that performs a single cycle and terminates."""

    class Config(LoopingThreadAgent.Config):
        limit = 1

    config: Config

    def cycle(self):
        pass


def make_control_events() -> ChildAgent.ControlEvents:
    """Control events already released, so the child runs without a supervisor."""
    setup_event, execute_event = threading.Event(), threading.Event()
    setup_event.set()
    execute_event.set()
    return ChildAgent.ControlEvents(setup_event, execute_event, threading.Event())


def make_state_events() -> ChildAgent.StateEvents:
    return ChildAgent.StateEvents(
        threading.Event(), threading.Event(), threading.Event()
    )


class TestPoolAgentConfig(unittest.TestCase):

    def test_orchestrator_config_defaults_to_none(self):
        config = PoolThreadAgent.Config()
        self.assertIsNone(config.orchestrator_config)

    def test_orchestrator_config_is_stored(self):
        inner_config = OrchestratorConfig(max_workers=3)
        config = PoolThreadAgent.Config(orchestrator_config=inner_config)
        self.assertIs(config.orchestrator_config, inner_config)

    def test_invalid_orchestrator_config_is_reported(self):
        config = PoolThreadAgent.Config(
            workloads=[JobSpec("child", AgentTemplate(ChildAgent))],
            orchestrator_config="tcp://*:5556",  # type: ignore[arg-type]
        )

        with self.assertRaises(ConfigValidationError) as raised:
            config._validate()

        self.assertEqual(
            [result.field for result in raised.exception.errors],
            ["orchestrator_config"],
        )

    def test_valid_orchestrator_config_is_not_reported(self):
        config = PoolThreadAgent.Config(
            workloads=[JobSpec("child", AgentTemplate(ChildAgent))],
            orchestrator_config=OrchestratorConfig(enable_command_interface=False),
        )

        self.assertEqual(config._validate(), [])


class TestPoolAgentSetup(unittest.TestCase):
    """Exercises the real inner orchestrator, no mocks."""

    def setUp(self):
        self.pools: list[PoolThreadAgent] = []

    def tearDown(self):
        for pool in self.pools:
            orchestrator = pool._orchestrator
            if orchestrator is None:
                continue
            orchestrator.shutdown()

    def make_pool(self, name: str, **config_kwargs) -> PoolThreadAgent:
        pool = PoolThreadAgent(
            name=name, config=PoolThreadAgent.Config(**config_kwargs)
        )
        # Out of a running agent, nothing has called setup_logger() yet.
        pool.setup_logger()
        self.pools.append(pool)
        return pool

    def test_inner_orchestrator_has_no_command_interface_by_default(self):
        """The default command port belongs to the parent orchestrator."""
        pool = self.make_pool("pool")
        pool.setup()

        self.assertFalse(pool.orchestrator.config.enable_command_interface)
        self.assertIsNone(pool.orchestrator.command_interface)

    def test_inner_orchestrator_uses_the_configured_config(self):
        inner_config = OrchestratorConfig(
            max_workers=3, enable_command_interface=False, check_interval=0.5
        )
        pool = self.make_pool("pool", orchestrator_config=inner_config)
        pool.setup()

        self.assertIs(pool.orchestrator.config, inner_config)
        self.assertEqual(pool.orchestrator.config.max_workers, 3)

    def test_several_pools_can_be_set_up_side_by_side(self):
        """Two pools used to fight over tcp://*:5555 and die on startup."""
        for index in range(2):
            pool = self.make_pool(
                f"pool{index}",
                workloads=[JobSpec(f"child{index}", AgentTemplate(ChildAgent))],
            )
            pool.setup()

            self.assertIsNone(pool.orchestrator.command_interface)
            self.assertEqual(len(pool.orchestrator.workloads()), 1)

    def test_a_pool_takes_children_as_agent_classes(self):
        pool = self.make_pool("pool", workloads=[JobSpec("child", ChildAgent)])
        pool.setup()

        self.assertEqual([w.name for w in pool.orchestrator.workloads()], ["child"])

    def test_pool_without_agents_registers_nothing(self):
        pool = self.make_pool("pool")
        pool.setup()

        self.assertEqual(pool.orchestrator.memory.agents, [])


class LongLivedChild(LoopingThreadAgent):
    """Thread agent that keeps cycling until it is asked to stop."""

    def cycle(self):
        time.sleep(0.01)


class TestPoolAgentTeardown(unittest.TestCase):
    """Covers what happens to the inner orchestrator when the pool closes."""

    def make_pool(
        self, names: list[str], limit: int, interval: float = 0.05
    ) -> PoolThreadAgent:
        entries = [
            DeploymentSpec(name, AgentTemplate(LongLivedChild), 1) for name in names
        ]

        class Pool(PoolThreadAgent):
            class Config(PoolThreadAgent.Config):
                execution_interval = interval
                workloads = entries

            config: Config

        return Pool(name="pool", config=Pool.Config(limit=limit))

    def test_on_close_stops_the_inner_agents(self):
        """Test the pool's agents do not outlive the pool itself."""
        pool = self.make_pool(["a", "b"], limit=2)
        pool.start()
        pool.join(timeout=10)

        self.assertFalse(pool.is_alive())
        for entry in pool.orchestrator.memory.agents:
            self.assertFalse(entry.is_alive(), f"{entry.name} outlived the pool")

    def test_on_close_releases_the_inner_orchestrator(self):
        """Test the inner message router is stopped, not left polling."""
        pool = self.make_pool(["a"], limit=2)
        pool.start()
        pool.join(timeout=10)

        self.assertFalse(pool.orchestrator.message_router.is_running())

    def test_a_pool_ends_with_its_last_run(self):
        """Test a pool at its limit does not wait for another interval."""
        pool = self.make_pool(["a"], limit=1, interval=60)
        pool.start()
        pool.join(timeout=10)
        ended = not pool.is_alive()
        pool.stop()
        pool.join(timeout=10)

        self.assertTrue(ended)
        for entry in pool.orchestrator.memory.agents:
            self.assertFalse(entry.is_alive(), f"{entry.name} outlived the pool")

    def test_on_close_without_setup_is_harmless(self):
        """Test closing a pool whose setup never ran does not raise."""
        pool = self.make_pool(["a"], limit=1)

        pool.on_close()  # no inner orchestrator was ever built

    def test_pool_agent_children_use_engine_quiescence(self):
        """Test a pool larger than max_workers does not strand its queue."""
        names = [f"w{index}" for index in range(2)]
        entries = [JobSpec(name, AgentTemplate(ChildAgent)) for name in names]

        class Pool(PoolThreadAgent):
            class Config(PoolThreadAgent.Config):
                execution_interval = 0.05
                workloads = entries
                orchestrator_config = OrchestratorConfig(
                    enable_command_interface=False,
                    max_workers=1,
                )

            config: Config

        pool = Pool(name="pool", config=Pool.Config(limit=40))
        pool.start()
        pool.join(timeout=20)

        self.assertFalse(pool.is_alive())
        snapshots = pool.orchestrator.workloads()
        self.assertEqual({item.name for item in snapshots}, set(names))
        self.assertTrue(all(item.result is OutcomeKind.SUCCEEDED for item in snapshots))
        self.assertTrue(all(item.attempts_started == 1 for item in snapshots))
        self.assertEqual(pool.orchestrator.worker_pool.occupied_count, 0)


def test_a_child_that_nobody_runs_does_not_keep_the_pool_open():
    class Pool(PoolThreadAgent):
        class Config(PoolThreadAgent.Config):
            execution_interval = 0.05
            workloads = [
                JobSpec("child", ChildAgent),
                JobSpec("idle", ChildAgent, start="manual"),
            ]
            orchestrator_config = OrchestratorConfig(enable_command_interface=False)

        config: Config

    # Without a limit: it ends when its orchestrator does.
    pool = Pool(name="pool")
    pool.start()
    try:
        pool.join(timeout=10)
        assert not pool.is_alive()
        assert pool.orchestrator.workload("child").result is OutcomeKind.SUCCEEDED
        idle = pool.orchestrator.workload("idle")
        assert (idle.runs_started, idle.result) == (0, None)
    finally:
        pool.control_events.stop_event.set()


@pytest.mark.slow
def test_pool_preloads_local_maps_before_child_specs(tmp_path):
    from test.test_template_revisions import run_spawn_scenario

    run_spawn_scenario("pool_maps", tmp_path)


if __name__ == "__main__":
    unittest.main()
