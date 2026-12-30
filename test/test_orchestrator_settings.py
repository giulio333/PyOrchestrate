"""The settings of an orchestrator given to its constructor."""

import pytest

from PyOrchestrate import Orchestrator, RunMode
from PyOrchestrate.config import ConfigValidationError


@pytest.fixture
def made():
    """Make orchestrators without a command port, and release them."""
    orchestrators = []

    def make(kind=Orchestrator, *args, **settings):
        if not args:
            settings.setdefault("enable_command_interface", False)
        orchestrators.append(kind(*args, **settings))
        return orchestrators[-1]

    yield make
    for orchestrator in orchestrators:
        orchestrator.shutdown()


def test_the_settings_are_those_of_a_config(made):
    settings = {"max_workers": 50, "run_mode": RunMode.DAEMON, "min_ready_time": 0.5}

    direct = made(**settings)
    config = Orchestrator.Config(enable_command_interface=False, **settings)
    nested = made(Orchestrator, config)

    assert direct.config.to_dict() == nested.config.to_dict()
    assert direct.config.max_workers == 50


def test_a_name_is_not_a_setting(made):
    assert made(name="main", max_workers=2).name == "main"


def test_an_unknown_setting_is_refused():
    with pytest.raises(
        TypeError, match="unknown setting 'max_worker', did you mean 'max_workers'"
    ):
        Orchestrator(max_worker=50)


def test_config_and_settings_do_not_mix():
    with pytest.raises(TypeError, match="config and also max_workers, run_mode: "):
        Orchestrator(Orchestrator.Config(), run_mode=RunMode.DAEMON, max_workers=50)


def test_an_invalid_value_is_refused():
    with pytest.raises(
        ConfigValidationError, match="max_workers must be greater than 0"
    ):
        Orchestrator(max_workers=0, enable_command_interface=False)


class Farm(Orchestrator):
    class Config(Orchestrator.Config):
        max_workers = 3
        region: str = "north"

    config: Config


def test_a_subclass_takes_its_own_settings(made):
    farm = made(Farm, region="south")
    assert (farm.config.region, farm.config.max_workers) == ("south", 3)
