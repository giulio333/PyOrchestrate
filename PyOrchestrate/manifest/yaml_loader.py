"""Bounded reading of a YAML manifest into plain data."""

import json
from pathlib import Path

from PyOrchestrate._install import install_command

DEFAULT_MANIFEST = "orchestrator.yaml"
"""Manifest the CLI reads, in the current directory, when it is given none."""

DEFAULT_AGENTS = "agents"
"""Module, or package, the CLI takes the agent classes from when it is given none."""

MAX_BYTES = 256 * 1024
"""Largest manifest accepted, in bytes."""

MAX_DEPTH = 32
"""Deepest nesting of mappings and sequences accepted."""


class ManifestError(ValueError):
    """A manifest, or the module providing its agents, cannot be used."""


def check_document(document: object) -> dict[str, object]:
    """Apply the limits of a manifest file to one received as JSON data.

    Args:
        document: The decoded document.

    Returns:
        The same document.

    Raises:
        ManifestError: If it is not a mapping, is nested too deeply, or takes
            more than 256 KiB as compact UTF-8 JSON.
    """
    if not isinstance(document, dict):
        raise ManifestError("the document must be a mapping")
    stack: list[tuple[object, int]] = [(document, 1)]
    while stack:
        item, depth = stack.pop()
        if not isinstance(item, (dict, list)):
            continue
        if depth > MAX_DEPTH:
            raise ManifestError(f"nested deeper than {MAX_DEPTH} levels")
        children = item.values() if isinstance(item, dict) else item
        stack.extend((child, depth + 1) for child in children)
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    # A lone surrogate is valid in JSON but has no UTF-8 form.
    if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise ManifestError(f"larger than {MAX_BYTES} bytes")
    return document


def load_manifest(path: Path) -> dict[str, object]:
    """Read one YAML document whose root is a mapping.

    The accepted YAML is limited to data: aliases, anchors, merge keys,
    explicit tags, duplicate keys and additional documents are rejected. Only
    ``true``/``false``, ``null`` and JSON numbers are typed when unquoted.

    Args:
        path: The manifest file, UTF-8 encoded and at most 256 KiB.

    Returns:
        The document as dictionaries, lists and scalars.

    Raises:
        ManifestError: If the file cannot be read or breaks a rule above, or
            when the ``manifest`` extra is not installed. The message names the
            file and may quote a duplicate key, never a value.
    """
    try:
        # Imported here so the rest of the package works without the extra.
        from PyOrchestrate.manifest.strict_yaml import StrictYAMLError, parse_mapping
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        raise ManifestError(
            f"{path}: reading a manifest requires the 'manifest' extra: "
            f"{install_command('manifest')}"
        ) from error
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
    except FileNotFoundError as error:
        reason = error.strerror
        if path == Path(DEFAULT_MANIFEST):
            reason = (
                "not found in this directory; go to the one of the project, pass -f, "
                "or start a project with 'pyorchestrate create'"
            )
        raise ManifestError(f"{path}: {reason}") from error
    except OSError as error:
        raise ManifestError(f"{path}: {error.strerror or 'cannot be read'}") from error
    if len(raw) > MAX_BYTES:
        raise ManifestError(f"{path}: larger than {MAX_BYTES} bytes")
    try:
        return parse_mapping(raw.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise ManifestError(f"{path}: not valid UTF-8") from error
    except StrictYAMLError as error:
        raise ManifestError(f"{path}: {error}") from error
