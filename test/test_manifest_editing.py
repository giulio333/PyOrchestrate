"""Manifests edited as data and written back as YAML."""

from copy import deepcopy
from pathlib import Path

import pytest

from PyOrchestrate.manifest.editing import apply_edits, view_document
from PyOrchestrate.manifest.strict_yaml import (
    StrictYAMLError,
    format_mapping,
    format_value,
    parse_mapping,
    parse_value,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError

EXAMPLE = (
    Path(__file__).parent.parent / "examples/projects/disk_monitor/orchestrator.yaml"
)
SENTINEL = "sentinel-value"
VALUES = [
    *("no", "012", "1e5", "-1E3", "1:30", "2026-12-22", "5", "5.0", "null", "~", ""),
    *("a: b", "# x", " x ", "x\ny", "\n", "è", "-", "=", "<<", "\u2028", "'q'", '"'),
    *("a\x85b", "a\u2029b", "a, b", "]", "x" * 500, "\U0001f600", "\x07", "\ud800"),
    *(5.0, 1e20, 1e-7, 10**30, True, None, [], {}, [1, {"a": 2.0}]),
]


@pytest.mark.parametrize("value", VALUES)
def test_written_yaml_reads_back_with_the_same_type(value):
    parsed = parse_mapping(format_mapping({"key": value}))["key"]
    assert (type(parsed), parsed) == (type(value), value)
    text = format_value(value)
    again = parse_value(text)
    assert (type(again), again) == (type(value), value)
    assert "\n" not in text


@pytest.mark.parametrize("text", ["1e999", "[-1e999]"])
def test_a_number_without_a_finite_value_is_refused(text):
    with pytest.raises(StrictYAMLError, match="out of range"):
        parse_value(text)


def test_nested_types_survive():
    value = {"list": [1, 1.0, "1", True], "map": {"no": "no", "1e5": 1e5}}
    assert repr(parse_mapping(format_mapping(value))) == repr(value)


def test_repeated_values_are_written_without_aliases():
    shared = {"key": 1}
    document = {"a": shared, "b": shared}
    assert parse_mapping(format_mapping(document)) == document


@pytest.mark.parametrize("text", ["a: 1\nb: 2\n---\nc: 3", "&a 1", "[1", "!!int '1'"])
def test_a_value_follows_the_rules_of_a_manifest(text):
    with pytest.raises(StrictYAMLError):
        parse_value(text)


def edit(path, **value):
    return {"op": "set", "path": path, **value}


def remove(*path):
    return {"op": "remove", "path": list(path)}


def test_an_edit_leaves_every_other_value_as_it_was():
    document = parse_mapping(EXAMPLE.read_text())
    before = deepcopy(document)
    path = ["deployments", "system-disk", "replicas"]
    edited = apply_edits(document, [edit(path, text="2")])
    assert document == before
    before["deployments"]["system-disk"]["replicas"] = 2
    assert repr(edited) == repr(before)
    assert type(edited["configMaps"]["disk-defaults"]["min_free_percent"]) is float


def test_edits_create_and_remove_resources():
    document = parse_mapping(EXAMPLE.read_text())
    edited = apply_edits(
        document,
        [
            edit(["deployments", "new", "agent"], string="DiskMonitor"),
            edit(["deployments", "new", "replicas"], text="1"),
            edit(["services", "new", "workload"], string="new"),
            edit(["gateway", "routes", 2, "path"], string="/new"),
            edit(["gateway", "routes", 2, "service"], string="new"),
            edit(["gateway", "routes", 2, "capabilities"], strings=["status"]),
            edit(["configMaps", "extra", "limits"], text="[1, 2.0]"),
            remove("configMaps", "disk-defaults"),
            remove("gateway", "routes", 0),
        ],
    )
    assert edited["deployments"]["new"] == {"agent": "DiskMonitor", "replicas": 1}
    assert edited["services"]["new"] == {"workload": "new"}
    assert edited["gateway"]["routes"] == [
        document["gateway"]["routes"][1],
        {"path": "/new", "service": "new", "capabilities": ["status"]},
    ]
    assert edited["configMaps"] == {"extra": {"limits": [1, 2.0]}}


@pytest.mark.parametrize("text", ["no", "5", "a: b", ""])
def test_string_edits_are_never_parsed(text):
    assert apply_edits({}, [edit(["key"], string=text)]) == {"key": text}


@pytest.mark.parametrize(
    "bad",
    [
        "text",
        {"op": "move", "path": ["key"]},
        {"path": ["key"], "text": "1"},
        edit([], text="1"),
        edit("key", text="1"),
        edit(["key", None], text="1"),
        edit(["key", True], text="1"),
        edit(["key"]),
        edit(["key"], text="1", string="1"),
        edit(["key"], text="1", more="1"),
        edit(["key"], text=1),
        edit(["key"], string=1),
        edit(["key"], strings="abc"),
        edit(["key"], strings=[1]),
        edit([0], text="1"),
        edit(["list", "key"], text="1"),
        edit(["list", 3], text="1"),
        edit(["list", -1], text="1"),
        edit(["scalar", "key"], text="1"),
        edit(["key"], text=f"[{SENTINEL}"),
        edit(["key"], text=f"a: {SENTINEL}\na: {SENTINEL}\n"),
        remove("missing"),
        remove("list", 2),
        remove("scalar", "key"),
        {"op": "remove", "path": ["scalar"], "text": "1"},
    ],
)
def test_malformed_edits_are_rejected(bad):
    document = {"list": [1, 2], "scalar": SENTINEL}
    with pytest.raises(ManifestError) as error:
        apply_edits(document, [bad])
    assert str(error.value).startswith("edits[0]")
    assert SENTINEL not in str(error.value)


def test_the_result_respects_the_limits_of_a_manifest():
    with pytest.raises(ManifestError, match="262144 bytes"):
        apply_edits({}, [edit(["key"], string="x" * 262144)])
    with pytest.raises(ManifestError, match="32 levels"):
        apply_edits({}, [edit(["key"] * 33, text="1")])


def test_view_marks_configuration_values():
    document = {
        "version": 1,
        "configMaps": {"shared": {"ratio": 10.0, "name": "5"}},
        "deployments": {
            "app": {
                "agent": "Worker",
                "replicas": 1,
                "config": {"path": "/tmp", "sizes": [1, 2], "nothing": None},
            },
            "plain": {"agent": "Worker", "replicas": 0},
        },
        "jobs": {"once": {"agent": "Worker", "config": {"ratio": 10.0}}},
    }
    before = deepcopy(document)
    view = view_document(document)
    assert document == before
    assert view["configMaps"]["shared"] == {
        "ratio": {"text": "10.0"},
        "name": {"string": "5"},
    }
    assert view["deployments"]["app"] == {
        "agent": "Worker",
        "replicas": 1,
        "config": {
            "path": {"string": "/tmp"},
            "sizes": {"text": "[1, 2]"},
            "nothing": {"text": "null"},
        },
    }
    assert view["deployments"]["plain"] == document["deployments"]["plain"]
    assert view["jobs"]["once"]["config"] == {"ratio": {"text": "10.0"}}


@pytest.mark.parametrize(
    "document, where",
    [
        ({"deployments": []}, "deployments"),
        ({"configMaps": {"a": 1}}, "configMaps.a"),
        ({"deployments": {"a": {"config": 1}}}, "deployments.a.config"),
        ({"jobs": []}, "jobs"),
        ({"jobs": {"a": SENTINEL}}, "jobs.a"),
        ({"jobs": {"a": {"config": 1}}}, "jobs.a.config"),
        ({"jobs": {"a": {"configRefs": {"b": 1}}}}, "jobs.a.configRefs.b"),
        ({"jobs": {"a": {"dependsOn": "b"}}}, "jobs.a.dependsOn"),
        ({"services": {"a": SENTINEL}}, "services.a"),
        ({"gateway": {"routes": {}}}, "gateway.routes"),
        ({"gateway": {"routes": [1]}}, "gateway.routes[0]"),
        ({"orchestrator": 1}, "orchestrator"),
    ],
)
def test_view_refuses_a_shape_a_form_cannot_show(document, where):
    with pytest.raises(ManifestError) as error:
        view_document(document)
    assert str(error.value).startswith(f"{where}: must be a ")
    assert SENTINEL not in str(error.value)
