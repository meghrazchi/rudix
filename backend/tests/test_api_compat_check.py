"""The public API breaking-change check (R10-01): rules, schema walk, and CLI."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.api.contract_compat import BREAKING_RULES, NON_BREAKING_RULES, breaking, compare

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "backend" / "scripts" / "check_api_compat.py"
BASELINE = REPO / "docs" / "api" / "contract" / "openapi.public.v1.json"
JSON = "application/json"

Doc = dict[str, Any]


def _doc(paths: Doc, schemas: Doc | None = None, security: Any = None, **extra: Any) -> Doc:
    document: Doc = {
        "openapi": "3.1.0",
        "info": {"title": "t", "version": "1"},
        "paths": paths,
        "components": {"schemas": schemas or {}},
    }
    if security is not None:
        document["security"] = security
    document.update(extra)
    return document


def _op(
    *,
    params: list[Doc] | None = None,
    body: Doc | None = None,
    response: Doc | None = None,
    status: str = "200",
    media: str = JSON,
    op_id: str = "op",
    **extra: Any,
) -> Doc:
    operation: Doc = {
        "operationId": op_id,
        "responses": {
            status: {"description": "ok", "content": {media: {"schema": response or {}}}}
        },
    }
    if params is not None:
        operation["parameters"] = params
    if body is not None:
        operation["requestBody"] = body
    operation.update(extra)
    return operation


def _path(**operations: Doc) -> Doc:
    return {"paths": {"/a": operations}}


def _one(operation: Doc, **kw: Any) -> Doc:
    return _doc({"/a": {"get": operation}}, **kw)


def _param(name: str = "q", location: str = "query", **schema: Any) -> Doc:
    required = schema.pop("required", False)
    parameter: Doc = {"name": name, "in": location, "required": required, "schema": schema}
    if not schema:
        parameter["schema"] = {"type": "string"}
    return parameter


def _body(schema: Doc, *, required: bool = True, media: str = JSON) -> Doc:
    return {"required": required, "content": {media: {"schema": schema}}}


def _obj(props: Doc, required: list[str] | None = None) -> Doc:
    return {"type": "object", "properties": props, "required": required or []}


STR = {"type": "string"}
NULLABLE_STR = {"anyOf": [{"type": "string"}, {"type": "null"}]}

# One minimal pair per breaking rule: (rule, baseline, current).
BREAKING_CASES: list[tuple[str, Doc, Doc]] = [
    ("path_removed", _one(_op()), _doc({})),
    (
        "operation_removed",
        _doc({"/a": {"get": _op(), "post": _op(op_id="p")}}),
        _doc({"/a": {"get": _op()}}),
    ),
    ("operation_id_changed", _one(_op(op_id="a")), _one(_op(op_id="b"))),
    ("parameter_removed", _one(_op(params=[_param()])), _one(_op(params=[]))),
    (
        "parameter_removed",
        _one(_op(params=[_param("X-Trace", "header")])),
        _one(_op(params=[_param("X-Trace", "query")])),
    ),
    (
        "parameter_became_required",
        _one(_op(params=[_param()])),
        _one(_op(params=[_param(required=True)])),
    ),
    ("required_parameter_added", _one(_op()), _one(_op(params=[_param(required=True)]))),
    (
        "parameter_type_changed",
        _one(_op(params=[_param(type="integer")])),
        _one(_op(params=[_param(type="boolean")])),
    ),
    (
        "parameter_format_changed",
        _one(_op(params=[_param(type="string", format="uuid")])),
        _one(_op(params=[_param(type="string", format="date-time")])),
    ),
    (
        "parameter_enum_value_removed",
        _one(_op(params=[_param(type="string", enum=["a", "b"])])),
        _one(_op(params=[_param(type="string", enum=["a"])])),
    ),
    (
        "parameter_enum_restricted",
        _one(_op(params=[_param(type="string")])),
        _one(_op(params=[_param(type="string", enum=["a"])])),
    ),
    (
        "parameter_constraint_tightened",
        _one(_op(params=[_param(type="string", maxLength=10)])),
        _one(_op(params=[_param(type="string", maxLength=5)])),
    ),
    (
        "request_body_added_required",
        _doc({"/a": {"post": _op()}}),
        _doc({"/a": {"post": _op(body=_body(STR))}}),
    ),
    (
        "request_body_became_required",
        _doc({"/a": {"post": _op(body=_body(STR, required=False))}}),
        _doc({"/a": {"post": _op(body=_body(STR))}}),
    ),
    (
        "request_media_type_removed",
        _doc({"/a": {"post": _op(body=_body(STR))}}),
        _doc({"/a": {"post": _op(body=_body(STR, media="multipart/form-data"))}}),
    ),
    (
        "request_property_removed",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR, "y": STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
    ),
    (
        "request_property_became_required",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR}, ["x"])))}}),
    ),
    (
        "required_request_property_added",
        _doc({"/a": {"post": _op(body=_body(_obj({})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR}, ["x"])))}}),
    ),
    (
        "request_type_changed",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "number"}})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "integer"}})))}}),
    ),
    (
        "request_format_changed",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "string", "format": "email"}})))}}),
    ),
    (
        "request_enum_value_removed",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"enum": ["a", "b"]}})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"enum": ["b"]}})))}}),
    ),
    (
        "request_enum_restricted",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "string", "enum": ["a"]}})))}}),
    ),
    (
        "request_constraint_tightened",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "string", "pattern": "^a$"}})))}}),
    ),
    (
        "request_nullable_removed",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": NULLABLE_STR})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
    ),
    ("response_success_status_removed", _one(_op()), _one(_op(status="201"))),
    ("response_media_type_removed", _one(_op()), _one(_op(media="text/plain"))),
    (
        "response_property_removed",
        _one(_op(response=_obj({"x": STR, "y": STR}, ["x", "y"]))),
        _one(_op(response=_obj({"x": STR}, ["x"]))),
    ),
    (
        "response_property_no_longer_required",
        _one(_op(response=_obj({"x": STR}, ["x"]))),
        _one(_op(response=_obj({"x": STR}))),
    ),
    (
        "response_type_changed",
        _one(_op(response=_obj({"x": {"type": "integer"}}))),
        _one(_op(response=_obj({"x": {"type": "number"}}))),
    ),
    (
        "response_format_changed",
        _one(_op(response=_obj({"x": {"type": "string", "format": "uuid"}}))),
        _one(_op(response=_obj({"x": STR}))),
    ),
    (
        "response_became_nullable",
        _one(_op(response=_obj({"x": STR}))),
        _one(_op(response=_obj({"x": NULLABLE_STR}))),
    ),
    ("security_requirement_added", _one(_op()), _one(_op(), security=[{"ApiKey": []}])),
    (
        "security_requirement_added",
        _one(_op(security=[{"ApiKey": []}])),
        _one(_op(security=[{"OAuth": []}])),
    ),
    (
        "security_requirement_added",
        _one(_op(security=[{"OAuth": ["read"]}])),
        _one(_op(security=[{"OAuth": ["read", "write"]}])),
    ),
]

# Additive changes: (expected non-breaking rule or None for "no finding", baseline, current).
NON_BREAKING_CASES: list[tuple[str | None, Doc, Doc]] = [
    ("path_added", _doc({}), _one(_op())),
    (
        "operation_added",
        _doc({"/a": {"get": _op()}}),
        _doc({"/a": {"get": _op(), "post": _op(op_id="p")}}),
    ),
    ("parameter_added", _one(_op()), _one(_op(params=[_param()]))),
    (
        "parameter_enum_value_added",
        _one(_op(params=[_param(type="string", enum=["a"])])),
        _one(_op(params=[_param(type="string", enum=["a", "b"])])),
    ),
    (
        "request_body_added_optional",
        _doc({"/a": {"post": _op()}}),
        _doc({"/a": {"post": _op(body=_body(STR, required=False))}}),
    ),
    (
        "request_property_added",
        _doc({"/a": {"post": _op(body=_body(_obj({})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": STR})))}}),
    ),
    (
        "request_enum_value_added",
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"enum": ["a"]}})))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"enum": ["a", "b"]}})))}}),
    ),
    (
        "response_property_added",
        _one(_op(response=_obj({}))),
        _one(_op(response=_obj({"x": STR}, ["x"]))),
    ),
    (
        "response_enum_value_added",
        _one(_op(response=_obj({"x": {"type": "string", "enum": ["a"]}}))),
        _one(_op(response=_obj({"x": {"type": "string", "enum": ["a", "b"]}}))),
    ),
    (
        "response_status_added",
        _one(_op()),
        _one(
            {
                **_op(),
                "responses": {**_op()["responses"], "409": {"description": "conflict"}},
            }
        ),
    ),
    ("operation_deprecated", _one(_op()), _one(_op(deprecated=True))),
    (
        "parameter_deprecated",
        _one(_op(params=[_param()])),
        _one(_op(params=[{**_param(), "deprecated": True}])),
    ),
    (
        "property_deprecated",
        _one(_op(response=_obj({"x": STR}))),
        _one(_op(response=_obj({"x": {"type": "string", "deprecated": True}}))),
    ),
    # Ignored entirely: descriptions, examples, info, servers, tags.
    (
        None,
        _one(_op(description="old", response={"type": "string", "description": "a"})),
        _one(_op(description="new", response={"type": "string", "examples": ["x"]})),
    ),
    (
        None,
        _one(_op()),
        {
            **_one(_op()),
            "info": {"title": "other", "version": "2"},
            "servers": [{"url": "https://example.test"}],
            "tags": [{"name": "t"}],
        },
    ),
    # Widening a request and narrowing a response are safe.
    (
        None,
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": "integer"}}, ["x"])))}}),
        _doc({"/a": {"post": _op(body=_body(_obj({"x": {"type": ["number", "null"]}})))}}),
    ),
    (
        None,
        _one(_op(response=_obj({"x": NULLABLE_STR, "n": {"type": "number"}}))),
        _one(_op(response=_obj({"x": STR, "n": {"type": "integer"}}, ["x"]))),
    ),
    (
        None,
        _doc({"/a": {"post": _op(body=_body(STR))}}),
        _doc({"/a": {"post": _op(body=_body(STR, required=False))}}),
    ),
    (
        None,
        _one(_op(params=[_param(type="string", format="uuid", maxLength=5)])),
        _one(_op(params=[_param(type="string", maxLength=50)])),
    ),
    (None, _one(_op(security=[{"ApiKey": []}])), _one(_op(security=[{"ApiKey": []}, {}]))),
    (None, _doc({"/a": {"post": _op(body=_body(STR))}}), _doc({"/a": {"post": _op()}})),
]


def _rules(findings: list[Any]) -> set[str]:
    return {finding.rule for finding in findings}


@pytest.mark.parametrize(("rule", "baseline", "current"), BREAKING_CASES)
def test_breaking_rule_is_reported(rule: str, baseline: Doc, current: Doc) -> None:
    found = breaking(compare(baseline, current))
    assert rule in _rules(found)
    assert all(finding.pointer.startswith("/paths/~1a") for finding in found)


def test_every_breaking_rule_has_a_case() -> None:
    assert {rule for rule, _, _ in BREAKING_CASES} == set(BREAKING_RULES)
    assert not set(BREAKING_RULES) & set(NON_BREAKING_RULES)


def test_every_non_breaking_rule_has_a_case() -> None:
    assert {rule for rule, _, _ in NON_BREAKING_CASES if rule} == set(NON_BREAKING_RULES)


@pytest.mark.parametrize(("rule", "baseline", "current"), NON_BREAKING_CASES)
def test_additive_change_passes(
    rule: str | None, baseline: Doc, current: Doc, tmp_path: Path
) -> None:
    findings = compare(baseline, current)
    assert breaking(findings) == []
    if rule is None:
        assert findings == []
    else:
        assert rule in _rules(findings)
        assert all(finding.severity == "non_breaking" for finding in findings)
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps(baseline))
    new.write_text(json.dumps(current))
    assert _script().main(["--baseline", str(old), "--current", str(new)]) == 0


def test_identical_documents_have_no_findings() -> None:
    document = _one(_op(params=[_param()], response=_obj({"x": STR}, ["x"])))
    assert compare(document, copy.deepcopy(document)) == []


def test_refs_are_resolved_in_each_document() -> None:
    baseline = _one(
        _op(response={"$ref": "#/components/schemas/Item"}),
        schemas={"Item": _obj({"id": STR, "name": STR}, ["id", "name"])},
    )
    current = _one(
        _op(response={"$ref": "#/components/schemas/Renamed"}),
        schemas={"Renamed": _obj({"id": STR}, ["id"])},
    )
    found = breaking(compare(baseline, current))
    assert [(f.rule, f.pointer.rsplit("/", 1)[-1]) for f in found] == [
        ("response_property_removed", "name")
    ]


def test_ref_cycle_terminates_and_still_finds_nested_changes() -> None:
    node = _obj(
        {
            "name": STR,
            "children": {"type": "array", "items": {"$ref": "#/components/schemas/Node"}},
            "parent": {"anyOf": [{"$ref": "#/components/schemas/Node"}, {"type": "null"}]},
            "wrapped": {"allOf": [{"$ref": "#/components/schemas/Node"}]},
        },
        ["name"],
    )
    baseline = _one(_op(response={"$ref": "#/components/schemas/Node"}), schemas={"Node": node})
    assert compare(baseline, copy.deepcopy(baseline)) == []
    current = copy.deepcopy(baseline)
    del current["components"]["schemas"]["Node"]["properties"]["name"]
    found = breaking(compare(baseline, current))
    assert _rules(found) == {"response_property_removed"}
    assert found[0].pointer.endswith("/schema/properties/name")


def test_self_referencing_ref_and_dangling_ref_do_not_loop() -> None:
    baseline = _one(
        _op(response={"$ref": "#/components/schemas/Loop"}),
        schemas={"Loop": {"$ref": "#/components/schemas/Loop"}},
    )
    assert compare(baseline, copy.deepcopy(baseline)) == []
    dangling = _one(_op(response={"$ref": "#/components/schemas/Missing"}))
    assert compare(dangling, dangling) == []
    assert breaking(compare(_one(_op(response={"$ref": "http://x/y"})), dangling)) == []


def test_union_branch_referring_back_to_its_schema_does_not_loop() -> None:
    def response(*branches: Doc) -> Doc:
        schemas = {
            "Expr": {"anyOf": [{"$ref": "#/components/schemas/Expr"}, *branches]},
            "Wrap": {"oneOf": [{"$ref": "#/components/schemas/Back"}, STR]},
            "Back": {"allOf": [{"$ref": "#/components/schemas/Wrap"}]},
        }
        body = _obj(
            {
                "e": {"$ref": "#/components/schemas/Expr"},
                "w": {"$ref": "#/components/schemas/Wrap"},
            }
        )
        return _one(_op(response=body), schemas=schemas)

    baseline = response(STR)
    assert compare(baseline, copy.deepcopy(baseline)) == []
    found = breaking(compare(baseline, response(STR, {"type": "integer"})))
    assert [(f.rule, f.pointer.rsplit("/", 1)[-1]) for f in found] == [
        ("response_type_changed", "e")
    ]


def test_all_of_members_are_merged() -> None:
    schemas = {
        "Base": _obj({"id": STR}, ["id"]),
        "Item": {"allOf": [{"$ref": "#/components/schemas/Base"}, _obj({"name": STR}, ["name"])]},
    }
    baseline = _one(_op(response={"$ref": "#/components/schemas/Item"}), schemas=schemas)
    assert compare(baseline, copy.deepcopy(baseline)) == []
    current = copy.deepcopy(baseline)
    current["components"]["schemas"]["Base"]["required"] = []
    assert _rules(breaking(compare(baseline, current))) == {"response_property_no_longer_required"}
    current = copy.deepcopy(baseline)
    current["components"]["schemas"]["Item"]["allOf"].pop(0)
    assert _rules(breaking(compare(baseline, current))) == {"response_property_removed"}


def test_nullable_via_any_of_one_of_and_type_lists() -> None:
    def response(schema: Doc) -> Doc:
        return _one(_op(response=_obj({"x": schema}, ["x"])))

    plain = response(STR)
    for nullable in (
        NULLABLE_STR,
        {"oneOf": [STR, {"type": "null"}]},
        {"type": ["string", "null"]},
        {"type": "string", "nullable": True},
        {"type": "string", "enum": ["a", None]},
    ):
        assert _rules(breaking(compare(plain, response(nullable)))) >= {
            "response_became_nullable"
        }, nullable
        assert breaking(compare(response(nullable), plain)) == []
    # The same union in both documents is no change at all.
    assert compare(response(NULLABLE_STR), response({"anyOf": [STR, {"type": "null"}]})) == []


def test_multi_branch_unions_compare_their_types() -> None:
    def request(schema: Doc) -> Doc:
        return _doc({"/a": {"post": _op(body=_body(_obj({"v": schema})))}})

    wide = request({"anyOf": [STR, {"type": "integer"}, {"type": "null"}]})
    narrow = request({"anyOf": [STR, {"type": "null"}]})
    assert _rules(breaking(compare(wide, narrow))) == {"request_type_changed"}
    assert breaking(compare(narrow, wide)) == []


def test_nested_arrays_and_additional_properties_are_walked() -> None:
    def response(inner: Doc) -> Doc:
        return _one(
            _op(
                response=_obj(
                    {
                        "rows": {"type": "array", "items": _obj({"cell": inner}, ["cell"])},
                        "meta": {"type": "object", "additionalProperties": inner},
                    }
                )
            )
        )

    found = breaking(compare(response({"type": "integer"}), response(STR)))
    pointers = sorted(f.pointer.split("/schema", 1)[1] for f in found)
    assert pointers == [
        "/properties/meta/additionalProperties",
        "/properties/rows/items/properties/cell",
    ]


def test_path_level_and_referenced_parameters_and_responses() -> None:
    components = {
        "schemas": {"Out": _obj({"id": STR}, ["id"])},
        "parameters": {"Q": _param("q")},
        "responses": {
            "Ok": {
                "description": "ok",
                "content": {JSON: {"schema": {"$ref": "#/components/schemas/Out"}}},
            }
        },
    }
    operation = {
        "operationId": "op",
        "parameters": [{"$ref": "#/components/parameters/Q"}],
        "responses": {"200": {"$ref": "#/components/responses/Ok"}},
    }
    baseline = {
        "openapi": "3.1.0",
        "paths": {"/a/{id}": {"parameters": [_param("id", "path")], "get": operation}},
        "components": components,
    }
    assert compare(baseline, copy.deepcopy(baseline)) == []

    current = copy.deepcopy(baseline)
    current["components"]["parameters"]["Q"]["required"] = True
    current["components"]["schemas"]["Out"]["properties"] = {}
    assert _rules(breaking(compare(baseline, current))) == {
        "parameter_became_required",
        "response_property_removed",
    }
    current = copy.deepcopy(baseline)
    current["paths"]["/a/{id}"]["parameters"] = []
    assert _rules(breaking(compare(baseline, current))) == {"parameter_removed"}
    # A parameter described with ``content`` instead of ``schema``.
    content_param = {"name": "f", "in": "query", "content": {JSON: {"schema": {"type": "integer"}}}}
    old = _one(_op(params=[content_param]))
    new = _one(_op(params=[{**content_param, "content": {JSON: {"schema": STR}}}]))
    assert _rules(breaking(compare(old, new))) == {"parameter_type_changed"}
    assert breaking(compare(old, _one(_op(params=[{"name": "f", "in": "query"}])))) == []


def test_global_security_applies_unless_the_operation_overrides_it() -> None:
    global_key = _one(_op(), security=[{"ApiKey": []}, {"Token": []}])
    assert compare(global_key, _one(_op(security=[{"ApiKey": []}]), security=[{"Other": []}])) != []
    narrowed = _one(_op(), security=[{"ApiKey": []}])
    assert _rules(breaking(compare(global_key, narrowed))) == {"security_requirement_added"}
    assert breaking(compare(narrowed, global_key)) == []
    public = _one(_op(security=[]), security=[{"ApiKey": []}])
    assert breaking(compare(public, _one(_op(), security=[]))) == []


def test_findings_serialise() -> None:
    finding = compare(_one(_op()), _doc({}))[0]
    assert finding.to_dict() == {
        "severity": "breaking",
        "rule": "path_removed",
        "pointer": "/paths/~1a",
        "message": "Path /a removed.",
    }


def test_deleting_a_path_from_the_real_document_is_breaking() -> None:
    document = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert breaking(compare(document, copy.deepcopy(document))) == []
    mutated = copy.deepcopy(document)
    removed = sorted(mutated["paths"])[0]
    del mutated["paths"][removed]
    found = breaking(compare(document, mutated))
    assert [(f.rule, f.pointer) for f in found] == [
        ("path_removed", "/paths/" + removed.replace("~", "~0").replace("/", "~1"))
    ]


# --- CLI -----------------------------------------------------------------------------


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_api_compat_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(tmp_path: Path, name: str, document: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_cli_exit_codes_and_text_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    old = _write(tmp_path, "old.json", _one(_op()))
    same = _write(tmp_path, "same.json", _one(_op()))
    gone = _write(tmp_path, "gone.json", _doc({}))
    assert script.main(["--baseline", str(old), "--current", str(same)]) == 0
    assert "no breaking change" in capsys.readouterr().out
    assert script.main(["--baseline", str(old), "--current", str(gone)]) == 1
    out = capsys.readouterr().out
    assert "BREAKING path_removed /paths/~1a" in out
    assert "The 1.0 contract" in out


def test_cli_usage_and_io_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    good = _write(tmp_path, "good.json", _one(_op()))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    array = _write(tmp_path, "array.json", [])
    missing = tmp_path / "missing.json"
    assert script.main(["--baseline", str(missing), "--current", str(good)]) == 2
    assert script.main(["--baseline", str(good), "--current", str(bad)]) == 2
    assert script.main(["--baseline", str(array), "--current", str(good)]) == 2
    assert script.main(["--baseline", str(tmp_path), "--current", str(good)]) == 2
    assert script.main(["--format", "yaml"]) == 2
    assert script.main(["--write-baseline", "--current", str(good)]) == 2
    err = capsys.readouterr().err
    assert "does not exist" in err and "not valid JSON" in err
    assert "cannot be used with --current" in err


def test_cli_json_format(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    old = _write(tmp_path, "old.json", _doc({"/a": {"get": _op()}, "/b": {"get": _op()}}))
    new = _write(tmp_path, "new.json", _doc({"/a": {"get": _op()}, "/c": {"get": _op()}}))
    assert script.main(["--baseline", str(old), "--current", str(new), "--format", "json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["breaking"] == 1 and payload["non_breaking"] == 1
    assert {f["rule"] for f in payload["findings"]} == {"path_removed", "path_added"}


def test_cli_text_report_is_capped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    old = _write(tmp_path, "old.json", _doc({f"/p{i}": {"get": _op()} for i in range(150)}))
    new = _write(tmp_path, "new.json", _doc({}))
    assert script.main(["--baseline", str(old), "--current", str(new)]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert sum(1 for line in lines if "path_removed" in line) == script.MAX_REPORT_LINES
    assert "  ... and 50 more" in lines


def test_cli_write_baseline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    original = _one(_op(response=_obj({"x": STR}, ["x"])))
    baseline = _write(tmp_path, "baseline.json", original)
    before = baseline.read_text(encoding="utf-8")

    broken = _one(_op(response=_obj({})))
    assert script.main(["--baseline", str(baseline), "--write-baseline"], lambda: broken) == 1
    assert baseline.read_text(encoding="utf-8") == before
    assert "NOT written" in capsys.readouterr().err

    additive = _one(_op(response=_obj({"x": STR, "y": STR}, ["x"])))
    assert script.main(["--baseline", str(baseline), "--write-baseline"], lambda: additive) == 0
    assert baseline.read_text(encoding="utf-8") == json.dumps(additive, indent=2) + "\n"
    assert "baseline written" in capsys.readouterr().err

    target = tmp_path / "missing-dir" / "baseline.json"
    assert script.main(["--baseline", str(target), "--write-baseline"], lambda: additive) == 2


def test_cli_write_baseline_reports_unwritable_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script()
    baseline = _write(tmp_path, "baseline.json", _one(_op()))

    def deny(self: Path, *args: Any, **kwargs: Any) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "write_text", deny)
    assert script.main(["--baseline", str(baseline), "--write-baseline"], lambda: _one(_op())) == 2
    assert "cannot write" in capsys.readouterr().err


def test_cli_default_baseline_is_the_committed_contract() -> None:
    script = _script()
    assert script.DEFAULT_BASELINE == BASELINE
    assert BASELINE.is_file()


def test_edge_cases_of_types_formats_enums_and_bounds() -> None:
    def request(schema: Doc) -> Doc:
        return _doc({"/a": {"post": _op(body=_body(_obj({"v": schema})))}})

    def response(schema: Doc) -> Doc:
        return _one(_op(response=_obj({"v": schema}, ["v"])))

    def rules(old: Doc, new: Doc) -> set[str]:
        return _rules(breaking(compare(old, new)))

    def num(**bounds: Any) -> Doc:
        return {"type": "number", **bounds}

    # Untyped schemas: properties imply an object, items an array, nothing means any value.
    assert rules(request({"properties": {"k": STR}}), request(_obj({"k": STR}))) == set()
    assert rules(request({"items": STR}), request({"type": "array", "items": STR})) == set()
    assert rules(request({"items": STR}), request(STR)) == {"request_type_changed"}
    assert rules(request({}), request(STR)) == {"request_type_changed"}
    assert rules(response(STR), response({})) == {"response_type_changed"}
    # Adding a format to a response or dropping a request enum is safe.
    assert rules(response(STR), response({"type": "string", "format": "uuid"})) == set()
    assert rules(request({"type": "string", "enum": ["a"]}), request(STR)) == set()
    # Raised lower bounds and incomparable bounds count as tighter.
    tightened = {"request_constraint_tightened"}
    assert rules(request(num(minimum=1)), request(num(minimum=3))) == tightened
    assert rules(request(num(maximum="x")), request(num(maximum=1))) == tightened
    assert rules(request(num(maximum=1)), request(num(maximum=1))) == set()
