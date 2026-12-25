"""What a user writes to configure the gateway: GatewayConfig and RouteSpec."""

from dataclasses import MISSING, fields
import inspect

import pytest

from PyOrchestrate import GatewayConfig, RouteSpec


def test_lists_and_tuples_describe_the_same_gateway():
    with_lists = GatewayConfig(
        routes=[
            RouteSpec(
                "reports",
                path="/reports",
                capabilities=["summarize", "publish"],
                side_effect_capabilities=["publish"],
            )
        ]
    )
    with_tuples = GatewayConfig(
        routes=(
            RouteSpec(
                service="reports",
                path="/reports",
                capabilities=("summarize", "publish"),
                side_effect_capabilities=("publish",),
            ),
        )
    )
    assert with_lists == with_tuples
    assert hash(with_lists) == hash(with_tuples)


def test_a_list_changed_later_does_not_change_the_route():
    names = ["summarize"]
    route = RouteSpec("reports", path="/reports", capabilities=names)
    names.append("publish")
    assert route.capabilities == ("summarize",)


@pytest.mark.parametrize("field", ["capabilities", "side_effect_capabilities"])
def test_a_single_name_is_not_taken_for_a_list_of_letters(field):
    names = {"capabilities": ["summarize"], field: "summarize"}
    with pytest.raises(ValueError, match=f"{field} must be a list or a tuple"):
        RouteSpec("reports", path="/reports", **names)


def test_a_single_route_is_not_taken_for_a_list():
    route = RouteSpec("reports", path="/reports", capabilities=["summarize"])
    with pytest.raises(ValueError, match="routes must be a list or a tuple"):
        GatewayConfig(routes=route)


@pytest.mark.parametrize(
    "options",
    [{"host": ""}, {"port": 65536}, {"port": "8001"}, {"auth_token_env": " "}],
)
def test_invalid_listener_settings_are_refused(options):
    with pytest.raises(ValueError):
        GatewayConfig(routes=[], **options)


@pytest.mark.parametrize("cls", [GatewayConfig, RouteSpec])
def test_every_setting_is_documented_and_keeps_one_default(cls):
    """The defaults are written on the fields and in the signature."""
    parameters = inspect.signature(cls).parameters
    assert list(parameters) == [field.name for field in fields(cls)]
    for field in fields(cls):
        default = parameters[field.name].default
        expected = (
            inspect.Parameter.empty if field.default is MISSING else field.default
        )
        assert default == expected
        assert f"\n    {field.name}: " in inspect.getdoc(cls)
