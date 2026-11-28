"""Breaking-change check for the public API contract (R10-01).

``compare(baseline, current)`` takes two parsed OpenAPI 3.1 documents (the committed 1.0
baseline ``docs/api/contract/openapi.public.v1.json`` and the live public export) and
returns a list of :class:`Finding`. A ``breaking`` finding means a client written against
the baseline can fail against the current document; ``non_breaking`` findings are additive
changes, reported for review and never a failure.

Each rule has a stable id (``Finding.rule``); docs/29 "The 1.0 contract" lists them in
plain words. ``info``, ``servers``, ``tags``, examples, and descriptions are ignored. The
schema walk (``$ref`` resolution with a cycle guard, ``allOf`` merging, nullable unions,
nested objects and arrays) lives in ``contract_compat_schema.py``.
"""

from __future__ import annotations

from typing import Any

from app.api.contract_compat_schema import (
    BREAKING,
    NON_BREAKING,
    Finding,
    Resolver,
    SchemaComparer,
    Severity,
    join,
)

__all__ = ["BREAKING_RULES", "NON_BREAKING_RULES", "Finding", "Severity", "breaking", "compare"]

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
PARAMETER_LOCATIONS = ("path", "query", "header", "cookie")

BREAKING_RULES: tuple[str, ...] = (
    "path_removed",
    "operation_removed",
    "operation_id_changed",
    "parameter_removed",
    "parameter_became_required",
    "required_parameter_added",
    "parameter_type_changed",
    "parameter_format_changed",
    "parameter_enum_value_removed",
    "parameter_enum_restricted",
    "parameter_constraint_tightened",
    "request_body_added_required",
    "request_body_became_required",
    "request_media_type_removed",
    "request_property_removed",
    "request_property_became_required",
    "required_request_property_added",
    "request_type_changed",
    "request_format_changed",
    "request_enum_value_removed",
    "request_enum_restricted",
    "request_constraint_tightened",
    "request_nullable_removed",
    "response_success_status_removed",
    "response_media_type_removed",
    "response_property_removed",
    "response_property_no_longer_required",
    "response_type_changed",
    "response_format_changed",
    "response_became_nullable",
    "security_requirement_added",
)

NON_BREAKING_RULES: tuple[str, ...] = (
    "path_added",
    "operation_added",
    "parameter_added",
    "parameter_enum_value_added",
    "request_body_added_optional",
    "request_property_added",
    "request_enum_value_added",
    "response_property_added",
    "response_enum_value_added",
    "response_status_added",
    "operation_deprecated",
    "parameter_deprecated",
    "property_deprecated",
)


def compare(baseline: dict[str, Any], current: dict[str, Any]) -> list[Finding]:
    """Return every difference between ``baseline`` and ``current`` that the rules cover."""
    findings: list[Finding] = []
    checker = _ContractChecker(baseline, current, findings)
    checker.run()
    return findings


def breaking(findings: list[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.severity == BREAKING]


def _dict(node: Any) -> dict[str, Any]:
    return node if isinstance(node, dict) else {}


def _requirements(node: Any) -> list[dict[str, frozenset[str]]]:
    """Normalise a security requirement list; ``[]`` or absent means anonymous access."""
    if not isinstance(node, list) or not node:
        return [{}]
    result: list[dict[str, frozenset[str]]] = []
    for alternative in node:
        if isinstance(alternative, dict):
            result.append(
                {
                    str(name): frozenset(str(scope) for scope in (scopes or []))
                    for name, scopes in alternative.items()
                }
            )
    return result or [{}]


def _satisfies(new: dict[str, frozenset[str]], old: dict[str, frozenset[str]]) -> bool:
    """True when a client holding ``old``'s credentials also meets ``new``."""
    return all(name in old and scopes <= old[name] for name, scopes in new.items())


class _ContractChecker:
    def __init__(
        self, baseline: dict[str, Any], current: dict[str, Any], findings: list[Finding]
    ) -> None:
        self.baseline = baseline
        self.current = current
        self.old_refs = Resolver(baseline)
        self.new_refs = Resolver(current)
        self.findings = findings
        self.schemas = SchemaComparer(self.old_refs, self.new_refs, findings)

    def add(self, severity: Severity, rule: str, pointer: str, message: str) -> None:
        self.findings.append(Finding(severity, rule, pointer, message))

    def run(self) -> None:
        old_paths = _dict(self.baseline.get("paths"))
        new_paths = _dict(self.current.get("paths"))
        for path, old_item in old_paths.items():
            pointer = join("", "paths", path)
            if path not in new_paths:
                self.add(BREAKING, "path_removed", pointer, f"Path {path} removed.")
                continue
            self._path_item(path, _dict(old_item), _dict(new_paths[path]), pointer)
        for path in new_paths.keys() - old_paths.keys():
            self.add(NON_BREAKING, "path_added", join("", "paths", path), f"Path {path} added.")

    def _path_item(
        self, path: str, old_item: dict[str, Any], new_item: dict[str, Any], pointer: str
    ) -> None:
        old_item, _ = self.old_refs.deref(old_item)
        new_item, _ = self.new_refs.deref(new_item)
        for method in HTTP_METHODS:
            child = join(pointer, method)
            label = f"{method.upper()} {path}"
            if method in old_item and method not in new_item:
                self.add(BREAKING, "operation_removed", child, f"Operation {label} removed.")
            elif method in new_item and method not in old_item:
                self.add(NON_BREAKING, "operation_added", child, f"Operation {label} added.")
            elif method in old_item:
                self._operation(old_item, new_item, method, label, child)

    def _operation(
        self,
        old_item: dict[str, Any],
        new_item: dict[str, Any],
        method: str,
        label: str,
        pointer: str,
    ) -> None:
        old_op = _dict(old_item[method])
        new_op = _dict(new_item[method])
        old_id, new_id = old_op.get("operationId"), new_op.get("operationId")
        if old_id is not None and old_id != new_id:
            self.add(
                BREAKING,
                "operation_id_changed",
                join(pointer, "operationId"),
                f"{label}: operationId changed from {old_id!r} to {new_id!r}.",
            )
        if not old_op.get("deprecated") and new_op.get("deprecated"):
            self.add(NON_BREAKING, "operation_deprecated", pointer, f"{label} is now deprecated.")
        self._parameters(
            self._merged_parameters(old_item, old_op, self.old_refs),
            self._merged_parameters(new_item, new_op, self.new_refs),
            pointer,
            label,
        )
        self._request_body(old_op.get("requestBody"), new_op.get("requestBody"), pointer, label)
        self._responses(_dict(old_op.get("responses")), _dict(new_op.get("responses")), pointer)
        self._security(old_op, new_op, pointer, label)

    @staticmethod
    def _merged_parameters(
        item: dict[str, Any], operation: dict[str, Any], resolver: Resolver
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Path-level parameters overridden by operation-level ones, keyed by (in, name)."""
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for source in (item.get("parameters"), operation.get("parameters")):
            for raw in source if isinstance(source, list) else []:
                parameter, _ = resolver.deref(raw)
                if isinstance(parameter, dict) and "name" in parameter:
                    merged[(str(parameter.get("in", "")), str(parameter["name"]))] = parameter
        return merged

    def _parameters(
        self,
        old: dict[tuple[str, str], dict[str, Any]],
        new: dict[tuple[str, str], dict[str, Any]],
        pointer: str,
        label: str,
    ) -> None:
        for key, old_param in old.items():
            location, name = key
            child = join(pointer, "parameters", location, name)
            if key not in new:
                self.add(
                    BREAKING,
                    "parameter_removed",
                    child,
                    f"{label}: {location} parameter {name!r} removed.",
                )
                continue
            new_param = new[key]
            if _required(new_param) and not _required(old_param):
                self.add(
                    BREAKING,
                    "parameter_became_required",
                    child,
                    f"{label}: {location} parameter {name!r} is now required.",
                )
            if not old_param.get("deprecated") and new_param.get("deprecated"):
                self.add(
                    NON_BREAKING,
                    "parameter_deprecated",
                    child,
                    f"{label}: {location} parameter {name!r} is now deprecated.",
                )
            self.schemas.compare(
                _parameter_schema(old_param),
                _parameter_schema(new_param),
                join(child, "schema"),
                "parameter",
            )
        for key in new.keys() - old.keys():
            location, name = key
            child = join(pointer, "parameters", location, name)
            if _required(new[key]):
                self.add(
                    BREAKING,
                    "required_parameter_added",
                    child,
                    f"{label}: new required {location} parameter {name!r}.",
                )
            else:
                self.add(
                    NON_BREAKING,
                    "parameter_added",
                    child,
                    f"{label}: optional {location} parameter {name!r} added.",
                )

    def _request_body(self, old_raw: Any, new_raw: Any, pointer: str, label: str) -> None:
        old_body, _ = self.old_refs.deref(old_raw)
        new_body, _ = self.new_refs.deref(new_raw)
        child = join(pointer, "requestBody")
        if not isinstance(new_body, dict):
            return  # A removed body only stops being read; clients that send one still work.
        if not isinstance(old_body, dict):
            if new_body.get("required") is True:
                self.add(
                    BREAKING,
                    "request_body_added_required",
                    child,
                    f"{label}: a request body is now required.",
                )
            else:
                self.add(
                    NON_BREAKING,
                    "request_body_added_optional",
                    child,
                    f"{label}: an optional request body was added.",
                )
            return
        if new_body.get("required") is True and old_body.get("required") is not True:
            self.add(
                BREAKING,
                "request_body_became_required",
                child,
                f"{label}: the request body is now required.",
            )
        old_content = _dict(old_body.get("content"))
        new_content = _dict(new_body.get("content"))
        for media_type, old_media in old_content.items():
            media_pointer = join(child, "content", media_type)
            if media_type not in new_content:
                self.add(
                    BREAKING,
                    "request_media_type_removed",
                    media_pointer,
                    f"{label}: request media type {media_type} no longer accepted.",
                )
                continue
            self.schemas.compare(
                _dict(old_media).get("schema"),
                _dict(new_content[media_type]).get("schema"),
                join(media_pointer, "schema"),
                "request",
            )

    def _responses(self, old: dict[str, Any], new: dict[str, Any], pointer: str) -> None:
        for status, old_raw in old.items():
            child = join(pointer, "responses", status)
            if status not in new:
                if str(status).startswith("2"):
                    self.add(
                        BREAKING,
                        "response_success_status_removed",
                        child,
                        f"Success status {status} removed.",
                    )
                continue
            old_response, _ = self.old_refs.deref(old_raw)
            new_response, _ = self.new_refs.deref(new[status])
            new_content = _dict(_dict(new_response).get("content"))
            for media_type, old_media in _dict(_dict(old_response).get("content")).items():
                media_pointer = join(child, "content", media_type)
                if media_type not in new_content:
                    self.add(
                        BREAKING,
                        "response_media_type_removed",
                        media_pointer,
                        f"Response {status} no longer returns {media_type}.",
                    )
                    continue
                self.schemas.compare(
                    _dict(old_media).get("schema"),
                    _dict(new_content[media_type]).get("schema"),
                    join(media_pointer, "schema"),
                    "response",
                )
        for status in new.keys() - old.keys():
            self.add(
                NON_BREAKING,
                "response_status_added",
                join(pointer, "responses", status),
                f"Response status {status} added.",
            )

    def _security(
        self, old_op: dict[str, Any], new_op: dict[str, Any], pointer: str, label: str
    ) -> None:
        old_req = _requirements(old_op.get("security", self.baseline.get("security")))
        new_req = _requirements(new_op.get("security", self.current.get("security")))
        for alternative in old_req:
            if not any(_satisfies(candidate, alternative) for candidate in new_req):
                names = ", ".join(sorted(alternative)) or "anonymous access"
                self.add(
                    BREAKING,
                    "security_requirement_added",
                    join(pointer, "security"),
                    f"{label}: clients using {names} no longer meet the security requirement.",
                )


def _required(parameter: dict[str, Any]) -> bool:
    return parameter.get("in") == "path" or parameter.get("required") is True


def _parameter_schema(parameter: dict[str, Any]) -> Any:
    if "schema" in parameter:
        return parameter["schema"]
    for media in _dict(parameter.get("content")).values():
        return _dict(media).get("schema")
    return None
