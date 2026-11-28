"""Schema-level comparison for the public API breaking-change check (R10-01).

Pure functions over parsed OpenAPI 3.1 documents; standard library only. The entry point
is :func:`compare_schema`, which walks a baseline and a current JSON Schema side by side
and records :class:`Finding` objects. ``contract_compat.py`` calls it for parameters,
request bodies, and responses.

Direction matters. A request schema is written by the client, so the server may accept
*more* than before (widening) but never less. A response schema is read by the client, so
the server may send *less variety* than before but never a new type, a missing property,
or a new ``null``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Severity = Literal["breaking", "non_breaking"]
Direction = Literal["request", "response", "parameter"]

BREAKING: Severity = "breaking"
NON_BREAKING: Severity = "non_breaking"

# Keys that never affect the wire contract; ignored everywhere.
IGNORED_KEYS = frozenset({"description", "summary", "title", "example", "examples"})
_LOWER_BOUNDS = ("minLength", "minimum", "exclusiveMinimum", "minItems", "minProperties")
_UPPER_BOUNDS = ("maxLength", "maximum", "exclusiveMaximum", "maxItems", "maxProperties")


@dataclass(frozen=True)
class Finding:
    """One difference between the baseline and the current document."""

    severity: Severity
    rule: str
    pointer: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "rule": self.rule,
            "pointer": self.pointer,
            "message": self.message,
        }


def escape(token: str) -> str:
    """Escape one JSON pointer reference token (RFC 6901)."""
    return token.replace("~", "~0").replace("/", "~1")


def join(pointer: str, *tokens: str) -> str:
    return pointer + "".join("/" + escape(token) for token in tokens)


class Resolver:
    """Resolves local ``$ref`` values (``#/...``) inside one document."""

    def __init__(self, document: dict[str, Any]) -> None:
        self._document = document

    def lookup(self, ref: str) -> Any:
        if not ref.startswith("#/"):
            return None
        node: Any = self._document
        for raw in ref[2:].split("/"):
            token = raw.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or token not in node:
                return None
            node = node[token]
        return node

    def deref(self, node: Any) -> tuple[Any, tuple[str, ...]]:
        """Follow a ``$ref`` chain; return the target and the refs walked (cycle-guarded).

        Sibling keys next to ``$ref`` (allowed in 3.1) override the target's keys.
        """
        refs: list[str] = []
        while isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if ref in refs:
                break
            refs.append(ref)
            target = self.lookup(ref)
            siblings = {key: value for key, value in node.items() if key != "$ref"}
            node = {**target, **siblings} if isinstance(target, dict) else siblings
        return node, tuple(refs)


@dataclass
class Shape:
    """A schema flattened for comparison: ``allOf`` merged, null branches folded."""

    types: frozenset[str] = frozenset()
    nullable: bool = False
    format: str | None = None
    enum: tuple[Any, ...] | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    required: frozenset[str] = frozenset()
    items: Any = None
    additional: Any = None
    deprecated: bool = False
    variants: list[Any] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)
    refs: tuple[str, ...] = ()


def _is_null(node: Any) -> bool:
    return isinstance(node, dict) and node.get("type") == "null" and len(node) == 1


def _merge(shape: Shape, node: dict[str, Any], resolver: Resolver, seen: frozenset[str]) -> None:
    raw_type = node.get("type")
    if isinstance(raw_type, str):
        raw_type = [raw_type]
    if isinstance(raw_type, list):
        names = {str(name) for name in raw_type}
        if "null" in names:
            shape.nullable = True
        shape.types = shape.types | frozenset(names - {"null"})
    if node.get("nullable") is True:
        shape.nullable = True
    if isinstance(node.get("format"), str):
        shape.format = node["format"]
    if isinstance(node.get("enum"), list):
        values = [value for value in node["enum"] if value is not None]
        if None in node["enum"]:
            shape.nullable = True
        shape.enum = tuple(values)
    if "const" in node and node["const"] is not None:
        shape.enum = (node["const"],)
    if isinstance(node.get("properties"), dict):
        shape.properties = {**shape.properties, **node["properties"]}
    if isinstance(node.get("required"), list):
        shape.required = shape.required | frozenset(str(name) for name in node["required"])
    if "items" in node:
        shape.items = node["items"]
    if "additionalProperties" in node:
        shape.additional = node["additionalProperties"]
    if node.get("deprecated") is True:
        shape.deprecated = True
    for key in (*_LOWER_BOUNDS, *_UPPER_BOUNDS, "pattern"):
        if key in node:
            shape.constraints[key] = node[key]
    for member in node.get("allOf") or []:
        target, refs = resolver.deref(member)
        if isinstance(target, dict) and not (set(refs) & seen):
            shape.refs = shape.refs + refs
            _merge(shape, target, resolver, seen | set(refs))
    for key in ("anyOf", "oneOf"):
        branches = node.get(key)
        if not isinstance(branches, list):
            continue
        rest = [branch for branch in branches if not _is_null(branch)]
        if len(rest) < len(branches):
            shape.nullable = True
        if len(rest) == 1:
            target, refs = resolver.deref(rest[0])
            if isinstance(target, dict) and not (set(refs) & seen):
                shape.refs = shape.refs + refs
                _merge(shape, target, resolver, seen | set(refs))
        else:
            shape.variants.extend(rest)


def shape_of(node: Any, resolver: Resolver, seen: frozenset[str] = frozenset()) -> Shape:
    """Flatten ``node``; ``seen`` holds the refs already being flattened (cycle guard)."""
    target, refs = resolver.deref(node)
    shape = Shape(refs=refs)
    if set(refs) & seen:
        return shape  # A union branch that refers back to a schema being flattened.
    if isinstance(target, dict):
        _merge(shape, target, resolver, seen | set(refs))
    if not shape.types:
        if shape.properties:
            shape.types = frozenset({"object"})
        elif shape.items is not None:
            shape.types = frozenset({"array"})
    walked = seen | set(shape.refs)
    for variant in shape.variants:
        shape.types = shape.types | shape_of(variant, resolver, walked).types
    return shape


def _covers(wide: frozenset[str], narrow: frozenset[str]) -> bool:
    """True when every type in ``narrow`` is accepted by ``wide`` (empty means any)."""
    if not wide:
        return True
    if not narrow:
        return False
    return all(name in wide or (name == "integer" and "number" in wide) for name in narrow)


class SchemaComparer:
    """Walks two schemas side by side and appends findings to ``findings``."""

    def __init__(self, baseline: Resolver, current: Resolver, findings: list[Finding]) -> None:
        self.baseline = baseline
        self.current = current
        self.findings = findings

    def add(self, severity: Severity, rule: str, pointer: str, message: str) -> None:
        self.findings.append(Finding(severity, rule, pointer, message))

    def compare(
        self,
        old_node: Any,
        new_node: Any,
        pointer: str,
        direction: Direction,
        stack: frozenset[tuple[tuple[str, ...], tuple[str, ...]]] = frozenset(),
    ) -> None:
        old = shape_of(old_node, self.baseline)
        new = shape_of(new_node, self.current)
        key = (old.refs, new.refs)
        if (old.refs or new.refs) and key in stack:
            return  # A recursive schema: this pair is already being compared higher up.
        stack = stack | {key}
        prefix = "parameter" if direction == "parameter" else direction
        self._types(old, new, pointer, direction, prefix)
        self._format(old, new, pointer, direction, prefix)
        self._enum(old, new, pointer, direction, prefix)
        self._nullable(old, new, pointer, direction)
        if direction != "response":
            self._constraints(old, new, pointer, prefix)
        if not old.deprecated and new.deprecated:
            self.add(NON_BREAKING, "property_deprecated", pointer, "Field is now deprecated.")
        self._properties(old, new, pointer, direction, stack)
        if old.items is not None and new.items is not None:
            self.compare(old.items, new.items, join(pointer, "items"), direction, stack)
        if isinstance(old.additional, dict) and isinstance(new.additional, dict):
            self.compare(
                old.additional,
                new.additional,
                join(pointer, "additionalProperties"),
                direction,
                stack,
            )

    def _types(
        self, old: Shape, new: Shape, pointer: str, direction: Direction, prefix: str
    ) -> None:
        ok = (
            _covers(new.types, old.types)
            if direction != "response"
            else _covers(old.types, new.types)
        )
        if not ok:
            self.add(
                BREAKING,
                f"{prefix}_type_changed",
                pointer,
                f"Type changed from {sorted(old.types) or 'any'} to {sorted(new.types) or 'any'}.",
            )

    def _format(
        self, old: Shape, new: Shape, pointer: str, direction: Direction, prefix: str
    ) -> None:
        if old.format == new.format:
            return
        # Dropping a format widens a request; adding one narrows a response. Both are safe.
        if direction != "response" and new.format is None:
            return
        if direction == "response" and old.format is None:
            return
        self.add(
            BREAKING,
            f"{prefix}_format_changed",
            pointer,
            f"Format changed from {old.format!r} to {new.format!r}.",
        )

    def _enum(
        self, old: Shape, new: Shape, pointer: str, direction: Direction, prefix: str
    ) -> None:
        if old.enum is None and new.enum is None:
            return
        old_values = list(old.enum or ())
        new_values = list(new.enum or ())
        if direction == "response":
            if new.enum is None or old.enum is None:
                return
            added = [value for value in new_values if value not in old_values]
            if added:
                self.add(
                    NON_BREAKING,
                    "response_enum_value_added",
                    pointer,
                    f"Enum values added: {added!r}.",
                )
            return
        if old.enum is None:
            self.add(
                BREAKING,
                f"{prefix}_enum_restricted",
                pointer,
                f"A free value is now limited to {new_values!r}.",
            )
            return
        if new.enum is None:
            return
        removed = [value for value in old_values if value not in new_values]
        if removed:
            self.add(
                BREAKING,
                f"{prefix}_enum_value_removed",
                pointer,
                f"Enum values removed: {removed!r}.",
            )
        added = [value for value in new_values if value not in old_values]
        if added:
            self.add(
                NON_BREAKING,
                f"{prefix}_enum_value_added",
                pointer,
                f"Enum values added: {added!r}.",
            )

    def _nullable(self, old: Shape, new: Shape, pointer: str, direction: Direction) -> None:
        if direction == "request" and old.nullable and not new.nullable:
            self.add(BREAKING, "request_nullable_removed", pointer, "null is no longer accepted.")
        if direction == "response" and new.nullable and not old.nullable:
            self.add(BREAKING, "response_became_nullable", pointer, "The value may now be null.")

    def _constraints(self, old: Shape, new: Shape, pointer: str, prefix: str) -> None:
        tightened: list[str] = []
        for key in _LOWER_BOUNDS:
            if key in new.constraints and (
                key not in old.constraints or _gt(new.constraints[key], old.constraints[key])
            ):
                tightened.append(key)
        for key in _UPPER_BOUNDS:
            if key in new.constraints and (
                key not in old.constraints or _gt(old.constraints[key], new.constraints[key])
            ):
                tightened.append(key)
        if new.constraints.get("pattern") not in (None, old.constraints.get("pattern")):
            tightened.append("pattern")
        if tightened:
            self.add(
                BREAKING,
                f"{prefix}_constraint_tightened",
                pointer,
                f"Accepts fewer values than before ({', '.join(tightened)}).",
            )

    def _properties(
        self,
        old: Shape,
        new: Shape,
        pointer: str,
        direction: Direction,
        stack: frozenset[tuple[tuple[str, ...], tuple[str, ...]]],
    ) -> None:
        side = "response" if direction == "response" else "request"
        for name, old_prop in old.properties.items():
            child = join(pointer, "properties", name)
            if name not in new.properties:
                self.add(BREAKING, f"{side}_property_removed", child, f"Property {name!r} removed.")
                continue
            was, now = name in old.required, name in new.required
            if side == "request" and now and not was:
                self.add(
                    BREAKING,
                    "request_property_became_required",
                    child,
                    f"Property {name!r} is now required.",
                )
            if side == "response" and was and not now:
                self.add(
                    BREAKING,
                    "response_property_no_longer_required",
                    child,
                    f"Property {name!r} may now be missing.",
                )
            self.compare(old_prop, new.properties[name], child, direction, stack)
        for name in new.properties.keys() - old.properties.keys():
            child = join(pointer, "properties", name)
            if side == "request" and name in new.required:
                self.add(
                    BREAKING,
                    "required_request_property_added",
                    child,
                    f"New required property {name!r}.",
                )
            else:
                self.add(
                    NON_BREAKING,
                    f"{side}_property_added",
                    child,
                    f"Property {name!r} added.",
                )


def _gt(left: Any, right: Any) -> bool:
    try:
        return bool(left > right)
    except TypeError:
        return bool(left != right)
