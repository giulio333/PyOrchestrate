"""A YAML subset with JSON's data model. Requires the ``manifest`` extra."""

import re

import yaml

MAX_DEPTH = 32
"""Deepest nesting of mappings and sequences accepted."""

_INTEGER = r"-?(?:0|[1-9][0-9]*)"
_SCALARS = (
    ("bool", r"true|false", "tf"),
    ("null", r"null|~|", ("n", "~", "")),
    ("int", _INTEGER, "-0123456789"),
    (
        "float",
        rf"{_INTEGER}(?:\.[0-9]+(?:[eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+)",
        "-0123456789",
    ),
)
_STRING = "tag:yaml.org,2002:str"


class StrictYAMLError(ValueError):
    """The text is outside the accepted subset; carries the position only."""

    def __init__(self, problem: str, mark: yaml.Mark | None = None) -> None:
        # str(mark) would quote the source line, which may hold a setting.
        where = f"line {mark.line + 1}, column {mark.column + 1}: " if mark else ""
        super().__init__(f"{where}{problem}")


class _StrictLoader(yaml.SafeLoader):
    # PyYAML follows YAML 1.1, where `no` is False, `012` is 10 and `1:30` is 90.
    yaml_implicit_resolvers: dict = {}

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self._level = 0

    def compose_node(self, parent, index):
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent) or event.anchor is not None:
            raise StrictYAMLError(
                "anchors and aliases are not allowed", event.start_mark
            )
        if event.tag is not None:
            raise StrictYAMLError("explicit tags are not allowed", event.start_mark)
        # Checked before descending, so nesting never reaches the recursion limit.
        nested = isinstance(event, yaml.CollectionStartEvent)
        if nested and self._level == MAX_DEPTH:
            raise StrictYAMLError(
                f"nested deeper than {MAX_DEPTH} levels", event.start_mark
            )
        self._level += nested
        node = super().compose_node(parent, index)
        self._level -= nested
        return node


for _tag, _pattern, _first in _SCALARS:
    _StrictLoader.add_implicit_resolver(
        f"tag:yaml.org,2002:{_tag}", re.compile(rf"(?:{_pattern})\Z"), list(_first)
    )


def _key(node: yaml.Node, seen: dict[str, object]) -> str:
    if not isinstance(node, yaml.ScalarNode) or node.tag != _STRING:
        raise StrictYAMLError("keys must be strings", node.start_mark)
    if node.value == "<<" and node.style is None:
        raise StrictYAMLError("merge keys are not allowed", node.start_mark)
    if node.value in seen:
        raise StrictYAMLError(f"duplicate key {node.value!r}", node.start_mark)
    return node.value


def _build(loader: _StrictLoader, node: yaml.Node) -> object:
    if isinstance(node, yaml.MappingNode):
        mapping: dict[str, object] = {}
        for key_node, value_node in node.value:
            key = _key(key_node, mapping)
            mapping[key] = _build(loader, value_node)
        return mapping
    if isinstance(node, yaml.SequenceNode):
        return [_build(loader, item) for item in node.value]
    try:
        return loader.construct_object(node)
    except ValueError as error:
        raise StrictYAMLError("number out of range", node.start_mark) from error


def parse_mapping(text: str) -> dict[str, object]:
    """Parse a single document whose root is a mapping."""
    try:
        loader = _StrictLoader(text)
        node = loader.get_single_node()
        root = _build(loader, node) if node is not None else None
    except StrictYAMLError:
        raise
    except yaml.MarkedYAMLError as error:
        problem = error.problem or "invalid YAML"
        if "tag handle" in problem:  # PyYAML quotes the handle, part of the value
            problem = "explicit tags are not allowed"
        raise StrictYAMLError(problem, error.problem_mark) from error
    except (yaml.YAMLError, ValueError, OverflowError) as error:
        # PyYAML lets chr() fail on an escape beyond the Unicode range.
        raise StrictYAMLError("invalid YAML") from error
    if not isinstance(root, dict):
        raise StrictYAMLError("the document must be a mapping")
    return root
