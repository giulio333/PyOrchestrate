"""Declaration, schema generation and validation of agent capabilities."""

import json
import math
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Literal, Optional, TypedDict

import pytest

from PyOrchestrate.core.agent import LoopingThreadAgent
from PyOrchestrate.core.capabilities import (
    CapabilityError,
    CapabilitySpec,
    ServiceError,
    capability,
    collect_capabilities,
)


class Point(TypedDict):
    x: int
    y: int


@dataclass
class Reading:
    zone: str
    value: float


@dataclass
class Batch:
    readings: list[Reading]
    origin: Point | None = None


class Sample(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()

    @capability(description="Echo a zone.")
    def echo(self, zone: str, times: int = 1) -> list[str]:
        return [zone] * times

    @capability(description="Store a reading.", side_effects=True, timeout=5.0)
    def store(self, reading: Reading, where: Point | None = None) -> Reading:
        return reading

    @capability(description="Count the readings of a batch.")
    def count(self, batch: Batch, mode: Literal["all", "valid"] = "all") -> int:
        return len(batch.readings)

    @capability(description="Return anything JSON.")
    def anything(self, payload: dict) -> list:
        return [payload]

    def not_exposed(self) -> None:
        pass


def sample_specs() -> dict[str, CapabilitySpec]:
    return collect_capabilities(Sample)


POINT_SCHEMA = {
    "type": "object",
    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
    "required": ["x", "y"],
    "additionalProperties": False,
}


def test_collects_declared_capabilities_with_metadata():
    specs = collect_capabilities(Sample)
    assert set(specs) == {"echo", "store", "count", "anything"}
    assert specs["store"].side_effects is True and specs["store"].timeout == 5.0
    assert specs["echo"].side_effects is False and specs["echo"].timeout == 30.0


def test_decorator_returns_the_method_unchanged_and_callable():
    agent = Sample.__new__(Sample)
    assert agent.echo("A", times=2) == ["A", "A"]


def test_input_schema_marks_defaults_optional():
    schema = sample_specs()["echo"].input_schema
    assert schema == {
        "type": "object",
        "properties": {"zone": {"type": "string"}, "times": {"type": "integer"}},
        "required": ["zone"],
        "additionalProperties": False,
    }
    assert schema["additionalProperties"] is False


def test_dataclass_and_optional_typeddict_schemas():
    store = sample_specs()["store"]
    assert store.input_schema["properties"]["where"] == {
        "anyOf": [POINT_SCHEMA, {"type": "null"}]
    }
    assert store.output_schema["required"] == ["zone", "value"]
    assert store.output_schema["properties"]["value"] == {"type": "number"}
    assert store.output_schema["additionalProperties"] is False


def test_nested_dataclass_literal_and_any_json_schemas():
    specs = sample_specs()
    count = specs["count"].input_schema["properties"]
    assert count["mode"] == {"enum": ["all", "valid"]}
    assert count["batch"]["required"] == ["readings"]
    assert count["batch"]["properties"]["readings"]["type"] == "array"
    assert count["batch"]["properties"]["readings"]["items"]["required"] == [
        "zone",
        "value",
    ]
    assert specs["anything"].input_schema["properties"]["payload"] == {"type": "object"}
    assert specs["anything"].output_schema == {"type": "array"}


def test_to_dict_has_the_documented_keys_and_is_json_serializable():
    import json

    data = sample_specs()["store"].to_dict()
    assert set(data) == {
        "name",
        "description",
        "side_effects",
        "timeout",
        "input_schema",
        "output_schema",
        "errors",
    }
    assert json.loads(json.dumps(data)) == data


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ({"zone": 3}, "zone"),
        ({"zone": "A", "extra": 1}, "extra"),
        ({}, "zone"),
        ({"zone": "A", "times": True}, "times"),
        ({"zone": "A", "times": 1.5}, "times"),
    ],
)
def test_check_arguments_rejects_wrong_type_unknown_and_missing(args, needle):
    with pytest.raises(CapabilityError) as caught:
        sample_specs()["echo"].check_arguments(args)
    assert caught.value.code == 400
    assert needle in str(caught.value)


def test_wrong_type_message_reads_naturally():
    with pytest.raises(CapabilityError, match="expected an integer, got str"):
        sample_specs()["echo"].check_arguments({"zone": "A", "times": "two"})


def test_check_arguments_accepts_valid_calls():
    echo = sample_specs()["echo"]
    echo.check_arguments({"zone": "A"})
    echo.check_arguments({"zone": "A", "times": 3})


def test_check_arguments_names_nested_path():
    store = sample_specs()["store"]
    with pytest.raises(CapabilityError) as caught:
        store.check_arguments(
            {"reading": {"zone": "B", "value": 1}, "where": {"x": "1", "y": 2}}
        )
    assert caught.value.code == 400
    assert "where.x" in str(caught.value)
    with pytest.raises(CapabilityError) as caught:
        store.check_arguments({"reading": {"zone": "B"}})
    assert "reading.value" in str(caught.value)
    with pytest.raises(CapabilityError) as caught:
        store.check_arguments({"reading": {"zone": "B", "value": 1, "z": 0}})
    assert "reading.z" in str(caught.value)


def test_check_arguments_accepts_int_for_float_and_null_for_optional():
    sample_specs()["store"].check_arguments(
        {"reading": {"zone": "B", "value": 1}, "where": None}
    )


def test_check_arguments_checks_list_items_and_literals():
    count = sample_specs()["count"]
    with pytest.raises(CapabilityError) as caught:
        count.check_arguments({"batch": {"readings": [{"zone": "A", "value": "x"}]}})
    assert "batch.readings[0].value" in str(caught.value)
    with pytest.raises(CapabilityError) as caught:
        count.check_arguments({"batch": {"readings": []}, "mode": "other"})
    assert "mode" in str(caught.value)


def test_check_arguments_rejects_non_json_in_any_json_parameter():
    anything = sample_specs()["anything"]
    anything.check_arguments({"payload": {"a": [1, 2.5, None, {"b": "c"}]}})
    with pytest.raises(CapabilityError) as caught:
        anything.check_arguments({"payload": {"a": [1, {"b": [3]}], "c": 1j}})
    assert caught.value.code == 400


def test_build_arguments_constructs_dataclasses():
    store = sample_specs()["store"]
    built = store.build_arguments({"reading": {"zone": "B", "value": 1}})
    assert built["reading"] == Reading("B", 1)
    assert isinstance(built["reading"], Reading)
    count = sample_specs()["count"].build_arguments(
        {"batch": {"readings": [{"zone": "A", "value": 2}], "origin": {"x": 1, "y": 2}}}
    )
    assert count["batch"] == Batch([Reading("A", 2)], {"x": 1, "y": 2})


def test_encode_result_converts_dataclass_and_rejects_non_json():
    specs = sample_specs()
    assert specs["store"].encode_result(Reading("B", 2.0)) == {
        "zone": "B",
        "value": 2.0,
    }
    with pytest.raises(CapabilityError) as caught:
        specs["echo"].encode_result({1, 2})
    assert caught.value.code == 500
    assert "set" in str(caught.value)


def test_encode_result_rejects_value_not_matching_return_type():
    with pytest.raises(CapabilityError) as caught:
        sample_specs()["echo"].encode_result(["a", 2])
    assert caught.value.code == 500
    assert "int" in str(caught.value)


class Precise(float):
    """A float subclass, like ``numpy.float64``."""


class Level(IntEnum):
    LOW = 1
    HIGH = 2


class _Numbers(LoopingThreadAgent):
    @capability(description="d")
    def ratio(self) -> float:
        return Precise(0.5)

    @capability(description="d")
    def level(self) -> int:
        return Level.HIGH

    @capability(description="d")
    def series(self) -> list[float]:
        return [Precise(1.5), Level.LOW, 2.0]

    @capability(description="d")
    def anything(self) -> dict:
        return {"ratio": Precise(0.25), "level": Level.LOW}


def test_encode_result_accepts_int_and_float_subclasses_as_plain_numbers():
    specs = collect_capabilities(_Numbers)

    results = {
        "ratio": specs["ratio"].encode_result(Precise(0.5)),
        "level": specs["level"].encode_result(Level.HIGH),
        "series": specs["series"].encode_result([Precise(1.5), Level.LOW, 2.0]),
        "anything": specs["anything"].encode_result(
            {"ratio": Precise(0.25), "level": Level.LOW}
        ),
    }

    assert results == {
        "ratio": 0.5,
        "level": 2,
        "series": [1.5, 1, 2.0],
        "anything": {"ratio": 0.25, "level": 1},
    }
    assert type(results["ratio"]) is float
    assert type(results["level"]) is int
    assert [type(item) for item in results["series"]] == [float, int, float]
    assert json.loads(json.dumps(results)) == results


def test_encode_result_still_rejects_bool_for_int_and_float_for_int():
    specs = collect_capabilities(_Numbers)

    for value in (True, Precise(2.0)):
        with pytest.raises(CapabilityError) as caught:
            specs["level"].encode_result(value)
        assert caught.value.code == 500


class _Measures(LoopingThreadAgent):
    @capability(description="d")
    def mean(self, value: float = 0.0) -> float:
        return value

    @capability(description="d")
    def maybe(self, value: float | None = None) -> float | None:
        return value

    @capability(description="d")
    def series(self, value: list[float]) -> list[float]:
        return value

    @capability(description="d")
    def zones(self, value: dict[str, float]) -> dict[str, float]:
        return value

    @capability(description="d")
    def batch(self, value: Batch) -> Batch:
        return value

    @capability(description="d")
    def any_list(self, value: list) -> list:
        return value

    @capability(description="d")
    def any_dict(self, value: dict) -> dict:
        return value


NOT_FINITE = [
    ("mean", lambda number: number, ""),
    ("maybe", lambda number: number, ""),
    ("series", lambda number: [1.0, number], "[1]"),
    ("zones", lambda number: {"A": number}, ".A"),
    (
        "batch",
        lambda number: {"readings": [{"zone": "A", "value": number}]},
        ".readings[0].value",
    ),
    ("any_list", lambda number: [{"a": [number]}], "[0].a[0]"),
    ("any_dict", lambda number: {"a": [1, {"b": number}]}, ".a[1].b"),
]


@pytest.mark.parametrize("number", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize(("name", "holding", "place"), NOT_FINITE)
def test_a_number_that_is_not_finite_is_refused(name, holding, place, number):
    spec = collect_capabilities(_Measures)[name]

    with pytest.raises(CapabilityError) as caught:
        spec.check_arguments({"value": holding(number)})
    assert caught.value.code == 400
    assert str(caught.value) == (
        f"Invalid argument 'value{place}': {number} is not a finite number"
    )

    with pytest.raises(CapabilityError) as caught:
        spec.encode_result(holding(number))
    assert caught.value.code == 500
    assert str(caught.value).endswith(
        f"at 'result{place}': {number} is not a finite number"
    )


def test_a_result_that_is_not_finite_is_refused_in_a_dataclass_and_a_subclass():
    specs = collect_capabilities(_Measures)

    with pytest.raises(CapabilityError, match=r"'result\.readings\[0\]\.value': nan"):
        specs["batch"].encode_result(Batch([Reading("A", math.nan)]))
    with pytest.raises(CapabilityError, match="'result': nan is not a finite number"):
        specs["mean"].encode_result(Precise("nan"))


def test_none_and_a_huge_integer_are_accepted_as_a_number():
    specs = collect_capabilities(_Measures)

    assert specs["maybe"].encode_result(None) is None
    # Too large for a float, and so for math.isfinite.
    assert specs["mean"].encode_result(10**400) == 10**400


class _AsyncMethod(LoopingThreadAgent):
    @capability(description="d")
    async def bad(self) -> str:
        return ""


class _Unannotated(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, zone) -> str:  # type: ignore[no-untyped-def]
        return ""


class _NoReturnAnnotation(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, zone: str):  # type: ignore[no-untyped-def]
        return ""


class _AnyTyped(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, value: Any) -> str:
        return ""


class _VarArgs(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, *values: int) -> str:
        return ""


class _VarKwargs(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, **values: int) -> str:
        return ""


class _IntUnion(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, value: int | str) -> str:
        return ""


class _OptionalUnion(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, value: Optional[int | str]) -> str:
        return ""


class _EmptyDescription(LoopingThreadAgent):
    @capability(description="  ")
    def bad(self) -> str:
        return ""


class _ZeroTimeout(LoopingThreadAgent):
    @capability(description="d", timeout=0)
    def bad(self) -> str:
        return ""


class _NegativeTimeout(LoopingThreadAgent):
    @capability(description="d", timeout=-1.0)
    def bad(self) -> str:
        return ""


class _IntKeyedDict(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, value: dict[int, str]) -> str:
        return ""


class _UnsupportedReturn(LoopingThreadAgent):
    @capability(description="d")
    def bad(self) -> tuple[int, int]:
        return (1, 2)


class _BadLiteral(LoopingThreadAgent):
    @capability(description="d")
    def bad(self, value: Literal[1.5]) -> str:  # type: ignore[valid-type]
        return ""


@pytest.mark.parametrize(
    "bad",
    [
        _AsyncMethod,
        _Unannotated,
        _NoReturnAnnotation,
        _AnyTyped,
        _VarArgs,
        _VarKwargs,
        _IntUnion,
        _OptionalUnion,
        _EmptyDescription,
        _ZeroTimeout,
        _NegativeTimeout,
        _IntKeyedDict,
        _UnsupportedReturn,
        _BadLiteral,
    ],
)
def test_bad_declarations_raise_type_error_naming_method(bad):
    with pytest.raises(TypeError) as caught:
        collect_capabilities(bad)
    message = str(caught.value)
    assert bad.__name__ in message
    assert "bad" in message


class _Parent(LoopingThreadAgent):
    @capability(description="parent version")
    def ping(self) -> str:
        return "parent"

    @capability(description="only in parent")
    def inherited(self) -> str:
        return "p"


class _Child(_Parent):
    @capability(description="child version", side_effects=True)
    def ping(self, extra: int = 0) -> str:
        return "child"


def test_subclass_overrides_inherited_capability():
    child = collect_capabilities(_Child)
    assert set(child) == {"ping", "inherited"}
    assert child["ping"].description == "child version"
    assert child["ping"].side_effects is True
    assert "extra" in child["ping"].input_schema["properties"]
    assert collect_capabilities(_Parent)["ping"].description == "parent version"


class _PlainOverride(_Parent):
    def inherited(self) -> str:
        return "no longer a capability"


def test_undecorated_override_drops_inherited_capability():
    assert set(collect_capabilities(_PlainOverride)) == {"ping"}
    assert set(collect_capabilities(_Parent)) == {"ping", "inherited"}


@dataclass
class WithDerived:
    a: str
    b: float
    c: None = field(init=False, default=None)


class _DerivedReturn(LoopingThreadAgent):
    @capability(description="d")
    def make(self) -> WithDerived:
        return WithDerived("x", 2.0)


def test_dataclass_init_false_field_is_left_out_of_schema_and_result():
    spec = collect_capabilities(_DerivedReturn)["make"]
    assert list(spec.output_schema["properties"]) == ["a", "b"]
    assert spec.encode_result(WithDerived("x", 2.0)) == {"a": "x", "b": 2.0}


class _Empty(LoopingThreadAgent):
    def cycle(self) -> None:
        super().cycle()


def test_class_without_capabilities_has_none():
    assert collect_capabilities(_Empty) == {}


def test_collection_is_cached_per_class():
    assert collect_capabilities(Sample) == collect_capabilities(Sample)
    assert collect_capabilities(Sample)["echo"] is collect_capabilities(Sample)["echo"]


class OutOfStock(ServiceError):
    """There are fewer pieces than asked.

    The data tells how many are left.
    """

    reason = "out_of_stock"


class SameReason(ServiceError):
    reason = "out_of_stock"


class Closed(ServiceError):
    reason = "closed"


def agent_with(errors: Any) -> type:
    class Shop(LoopingThreadAgent):
        @capability(description="Take pieces.", errors=errors)
        def take(self) -> None: ...

    return Shop


def test_errors_are_part_of_the_declaration():
    told = collect_capabilities(agent_with([OutOfStock, Closed]))["take"].to_dict()
    assert told["errors"] == [
        {
            "reason": "out_of_stock",
            "description": "There are fewer pieces than asked.\n\n"
            "The data tells how many are left.",
        },
        {"reason": "closed", "description": None},
    ]
    assert sample_specs()["echo"].to_dict()["errors"] == []


@pytest.mark.parametrize(
    ("errors", "said"),
    [
        (OutOfStock, "must be a list"),
        (["out_of_stock"], "subclass of ServiceError"),
        ([ValueError], "subclass of ServiceError"),
        ([ServiceError], "subclass of ServiceError"),
        ([OutOfStock, SameReason], "out_of_stock"),
    ],
)
def test_errors_that_are_not_valid_are_refused(errors, said):
    with pytest.raises(TypeError, match=f"Invalid capability Shop.take: .*{said}"):
        collect_capabilities(agent_with(errors))
