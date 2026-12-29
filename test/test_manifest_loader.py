"""Boundary tests for the strict YAML manifest reader."""

from pathlib import Path
import subprocess
import sys

import pytest

from PyOrchestrate.manifest.yaml_loader import ManifestError, load_manifest


def write(tmp_path: Path, content: str | bytes) -> Path:
    path = tmp_path / "app.yaml"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def test_loads_single_mapping(tmp_path):
    path = write(tmp_path, "version: 1\ndeployments: {}\n")

    assert load_manifest(path) == {"version": 1, "deployments": {}}


def test_scalars_are_not_reinterpreted(tmp_path):
    path = write(
        tmp_path,
        "strings: [no, on, 012, 1:30, 2026-12-22, .inf, 0x1F, 1_000, 'true']\n"
        "values: [true, false, null, ~, 0, 5, -3, 1.5, 1e3]\n"
        "empty:\n",
    )

    document = load_manifest(path)

    assert document["strings"] == [
        *("no", "on", "012", "1:30", "2026-12-22", ".inf", "0x1F", "1_000", "true")
    ]
    values = document["values"]
    assert isinstance(values, list)
    assert values == [True, False, None, None, 0, 5, -3, 1.5, 1000.0]
    assert [type(value) for value in values[4:]] == [int, int, int, float, float]
    assert document["empty"] is None


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("version: 1\nversion: 1\n", id="duplicate-key"),
        pytest.param("a:\n  b: 1\n  b: 2\n", id="nested-duplicate-key"),
        pytest.param("version: 1\n---\nversion: 1\n", id="two-documents"),
        pytest.param("a: &x {b: 1}\nc: *x\n", id="alias"),
        pytest.param("a: &x {b: 1}\n", id="anchor"),
        pytest.param("a:\n  <<: {b: 1}\n", id="merge"),
        pytest.param("a: !!str 1\n", id="explicit-tag"),
        pytest.param("a: !!python/name:os.system x\n", id="python-tag"),
        pytest.param("1: a\n", id="integer-key"),
        pytest.param("? [a]\n: b\n", id="collection-key"),
        pytest.param("- a\n", id="list-root"),
        pytest.param("", id="empty"),
        pytest.param("a: [1\n", id="syntax"),
        pytest.param(b"a: \xff\n", id="invalid-utf8"),
        pytest.param("a: " + "9" * 5000 + "\n", id="huge-integer"),
        pytest.param('a: "\\UFFFFFFFF"\n', id="escape-out-of-range"),
        pytest.param("a: b\n#" + "x" * 262144, id="oversized"),
        pytest.param("a: " + "[" * 32 + "]" * 32, id="33-levels"),
        pytest.param("a: " + "[" * 100_000, id="deep-nesting"),
    ],
)
def test_rejects_ambiguous_or_oversized_input(tmp_path, content):
    path = write(tmp_path, content)

    with pytest.raises(ManifestError) as caught:
        load_manifest(path)

    assert str(path) in str(caught.value)


def test_accepts_input_at_the_limits(tmp_path):
    head = "a: " + "[" * 31 + "]" * 31 + "\n#"
    path = write(tmp_path, head + "x" * (262144 - len(head)))

    assert "a" in load_manifest(path)


def test_syntax_error_gives_position_without_quoting_the_source(tmp_path):
    path = write(tmp_path, "a: ok\nb: 'sentinel-value\n")

    with pytest.raises(ManifestError) as caught:
        load_manifest(path)

    assert "line" in str(caught.value)
    assert "sentinel-value" not in str(caught.value)


def test_tag_error_does_not_quote_the_value(tmp_path):
    path = write(tmp_path, "password: !s3cret!pw\n")

    with pytest.raises(ManifestError) as caught:
        load_manifest(path)

    assert "line 1" in str(caught.value)
    assert "s3cret" not in str(caught.value)


def test_missing_file_is_a_manifest_error(tmp_path):
    path = tmp_path / "missing.yaml"

    with pytest.raises(ManifestError, match="missing.yaml"):
        load_manifest(path)


def test_missing_extra_names_the_install_command(tmp_path):
    path = write(tmp_path, "version: 1\n")
    code = (
        "import sys; sys.modules['yaml'] = None\n"
        "from pathlib import Path\n"
        "from PyOrchestrate.manifest.yaml_loader import ManifestError, load_manifest\n"
        "try: load_manifest(Path(sys.argv[1]))\n"
        "except ManifestError as error: print(error)\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code, str(path)],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert (
        'pip install "PyOrchestrate[manifest] @ '
        'git+https://github.com/giulio333/PyOrchestrate.git"'
    ) in result.stdout, result.stderr
