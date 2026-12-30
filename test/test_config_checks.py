"""Declarative configuration rules and their validation policy."""

import pytest

from PyOrchestrate.core.agent import PeriodicThreadAgent
from PyOrchestrate.core.base.base import BaseClassConfig
from PyOrchestrate.core.utilities.validation import (
    ConfigValidationError,
    ConfigValidationWarning,
    ValidationPolicy,
    check,
)


def test_diamond_inherits_each_rule_once_and_uses_the_mro_override():
    class Root(BaseClassConfig):
        @check("root", "root rule")
        def root_rule(self) -> bool:
            return False

        @check("root_choice", "root choice")
        def choice(self) -> bool:
            return False

    class Left(Root):
        @check("left_choice", "left choice")
        def choice(self) -> bool:
            return False

    class Right(Root):
        @check("right_choice", "right choice")
        def choice(self) -> bool:
            return False

        @check("right", "right rule")
        def right_rule(self) -> bool:
            return False

    class Config(Left, Right):
        @check("local", "local rule")
        def local_rule(self) -> bool:
            return False

    with pytest.raises(ConfigValidationError) as raised:
        Config()._validate()

    assert [result.field for result in raised.value.results] == [
        "root",
        "left_choice",
        "right",
        "local",
    ]
    assert "[left_choice] left choice" in str(raised.value)


def test_check_reads_constructor_settings_even_when_a_key_matches_its_method():
    class Config(BaseClassConfig):
        threshold: int

        @check("threshold", "must be greater than zero")
        def positive_threshold(self) -> bool:
            return self.threshold > 0

    assert Config(threshold=1, positive_threshold=None)._validate() == []
    with pytest.raises(ConfigValidationError, match=r"\[threshold\]"):
        Config(threshold=0, positive_threshold=None)._validate()


@pytest.mark.parametrize(
    "severity,policy,exception",
    [
        ("error", ValidationPolicy(), ConfigValidationError),
        ("error", ValidationPolicy(ignore_errors=True), None),
        ("warning", ValidationPolicy(), ConfigValidationWarning),
        ("warning", ValidationPolicy(ignore_warnings=False), ConfigValidationError),
        ("critical", ValidationPolicy(ignore_errors=True), ConfigValidationError),
    ],
)
def test_policy_applies_to_decorated_checks(severity, policy, exception):
    class Config(BaseClassConfig):
        @check("setting", "rule failed", severity=severity)
        def rule(self) -> bool:
            return False

    config = Config(validation_policy=policy)
    if exception is None:
        assert [result.field for result in config._validate()] == ["setting"]
    else:
        with pytest.raises(exception) as raised:
            config._validate()
        assert [result.severity.value for result in raised.value.results] == [severity]


def test_legacy_override_explains_how_to_migrate():
    with pytest.raises(TypeError, match=r"validate\(\).*@check"):

        class LegacyConfig(BaseClassConfig):
            def validate(self):
                return []


@pytest.mark.parametrize("name", ["_validate", "_config_checks"])
def test_check_cannot_replace_the_validation_runner_or_registry(name):
    def rule(config) -> bool:
        return False

    with pytest.raises(TypeError, match=rf"{name}.*reserved"):
        type(
            "Config", (BaseClassConfig,), {name: check("setting", "rule failed")(rule)}
        )


@pytest.mark.parametrize("field", ["execution_interval", "min_interval"])
def test_periodic_config_rejects_nan_intervals(field):
    config = PeriodicThreadAgent.Config(**{field: float("nan")})

    with pytest.raises(ConfigValidationError, match=rf"\[{field}\]"):
        config._validate()
