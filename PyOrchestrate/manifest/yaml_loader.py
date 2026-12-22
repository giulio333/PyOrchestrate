"""Bounded reading of a YAML manifest into plain data."""

from pathlib import Path

MAX_BYTES = 256 * 1024
"""Largest manifest accepted, in bytes."""


class ManifestError(ValueError):
    """A manifest, or the module providing its agents, cannot be used."""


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
            "pip install 'PyOrchestrate[manifest]'"
        ) from error
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_BYTES + 1)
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
