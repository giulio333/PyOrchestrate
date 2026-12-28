"""Edit a manifest from a browser, which cannot tell ``10.0`` from ``10``.

JavaScript has a single number type, so a document sent through it as JSON would
come back with its floats turned into integers. The browser keeps the YAML text
and sends single edits, with every number written as text.
"""

from collections.abc import Mapping, Sequence
from copy import deepcopy

from PyOrchestrate.manifest.strict_yaml import (
    StrictYAMLError,
    format_value,
    parse_value,
)
from PyOrchestrate.manifest.yaml_loader import ManifestError, check_document


def _value(edit: Mapping[str, object]) -> object:
    kinds = edit.keys() - {"op", "path"}
    if len(kinds) != 1:
        raise ManifestError("expected one of text, string or strings")
    kind = kinds.pop()
    value = edit[kind]
    if kind == "strings":
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return list(value)
        raise ManifestError("strings must be a list of strings")
    if kind not in ("text", "string"):
        raise ManifestError("expected one of text, string or strings")
    if not isinstance(value, str):
        raise ManifestError(f"{kind} must be a string")
    if kind == "string":
        return value
    try:
        return parse_value(value)
    except StrictYAMLError as error:
        raise ManifestError(str(error)) from error


def _check_key(container: object, key: str | int, *, new: bool) -> None:
    """Check that a key exists in its container, or can be added to it."""
    if isinstance(container, dict) and isinstance(key, str):
        if new or key in container:
            return
        raise ManifestError("no such field")
    if isinstance(container, list) and isinstance(key, int):
        if 0 <= key < len(container) + new:
            return
        raise ManifestError("no such item")
    raise ManifestError("the path does not match the document")


def _put(container, key: str | int, value: object) -> None:
    if isinstance(container, list) and key == len(container):
        container.append(value)
    else:
        container[key] = value


def _apply(document: dict[str, object], edit: object) -> None:
    if not isinstance(edit, Mapping) or edit.get("op") not in ("set", "remove"):
        raise ManifestError("op must be set or remove")
    path = edit.get("path")
    if (
        not isinstance(path, list)
        or not path
        or not all(type(key) in (str, int) for key in path)
    ):
        raise ManifestError("path must be a nonempty list of names and positions")
    setting = edit["op"] == "set"
    if not setting and len(edit) != 2:
        raise ManifestError("remove takes only a path")
    value = _value(edit) if setting else None
    node: object = document
    for key, following in zip(path, path[1:]):
        _check_key(node, key, new=setting)
        missing = key not in node if isinstance(node, dict) else key == len(node)  # type: ignore[arg-type]
        if missing:
            _put(node, key, [] if isinstance(following, int) else {})
        node = node[key]  # type: ignore[index]
    _check_key(node, path[-1], new=setting)
    if setting:
        _put(node, path[-1], value)
    else:
        del node[path[-1]]  # type: ignore[attr-defined]


def apply_edits(
    document: Mapping[str, object], edits: Sequence[object]
) -> dict[str, object]:
    """Return a copy of a manifest with the edits of a form applied in order.

    The result is not compiled: it may describe resources that do not fit.

    Args:
        document: The manifest as plain data.
        edits: Each one is ``{"op": "set", "path": [...]}`` plus the value as
            ``text`` (YAML), ``string`` or ``strings``, or
            ``{"op": "remove", "path": [...]}``. A path holds names and list
            positions; missing parents are created, and the position after the
            last one appends.

    Returns:
        The edited document.

    Raises:
        ManifestError: At the first edit that cannot be applied, by position, or
            when the result breaks the limits of a manifest.
    """
    result = deepcopy(dict(document))
    for index, edit in enumerate(edits):
        try:
            _apply(result, edit)
        except ManifestError as error:
            raise ManifestError(f"edits[{index}]: {error}") from error
    return check_document(result)


def _mapping(value: object, path: str) -> dict:
    if not isinstance(value, dict):
        raise ManifestError(f"{path}: must be a mapping")
    return value


def _list(value: object, path: str) -> list:
    if not isinstance(value, list):
        raise ManifestError(f"{path}: must be a list")
    return value


def _mark(values: dict) -> dict[str, dict[str, str]]:
    return {
        name: (
            {"string": value}
            if isinstance(value, str)
            else {"text": format_value(value)}
        )
        for name, value in values.items()
    }


def view_document(document: Mapping[str, object]) -> dict[str, object]:
    """Return a manifest in the form a browser can show without losing types.

    The values of ConfigMaps and of ``config`` become ``{"string": ...}`` or
    ``{"text": ...}``, the YAML of any other value.

    Args:
        document: The manifest as plain data.

    Returns:
        The document with its configuration values marked.

    Raises:
        ManifestError: If a section does not have the shape a form expects.
    """
    view = deepcopy(dict(document))
    _mapping(view.get("orchestrator", {}), "orchestrator")
    maps = _mapping(view.get("configMaps", {}), "configMaps")
    for name, values in maps.items():
        maps[name] = _mark(_mapping(values, f"configMaps.{name}"))
    for section in ("deployments", "jobs"):
        for name, item in _mapping(view.get(section, {}), section).items():
            path = f"{section}.{name}"
            if "config" in _mapping(item, path):
                item["config"] = _mark(_mapping(item["config"], f"{path}.config"))
            refs = _mapping(item.get("configRefs", {}), f"{path}.configRefs")
            for field, ref in refs.items():
                _mapping(ref, f"{path}.configRefs.{field}")
            _list(item.get("dependsOn", []), f"{path}.dependsOn")
    for name, item in _mapping(view.get("services", {}), "services").items():
        _mapping(item, f"services.{name}")
    gateway = _mapping(view.get("gateway", {}), "gateway")
    for index, route in enumerate(_list(gateway.get("routes", []), "gateway.routes")):
        path = f"gateway.routes[{index}]"
        _list(_mapping(route, path).get("capabilities", []), f"{path}.capabilities")
    return view
