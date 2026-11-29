"""Pure-function tests for prompt template rendering and definition validation."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.prompt_templates.services.rendering import (
    PromptTemplateValidationError,
    build_schema_from_variables,
    extract_template_variables,
    render_prompt_template,
    validate_template_definition,
    validate_variable_names,
)


def _validate(**overrides: Any) -> None:
    kwargs: dict[str, Any] = {
        "content": "Hello {{ name }}",
        "variables": [{"name": "name"}],
        "variable_schema": {},
        "preview_context": {"name": "Ada"},
    }
    kwargs.update(overrides)
    validate_template_definition(**kwargs)


def test_extract_and_render_variables() -> None:
    assert extract_template_variables("{{a}} {{ b }} {{a}} {{1x}}") == {"a", "b"}
    rendered = render_prompt_template("{{a}}-{{ n }}-{{ f }}", {"a": "x", "n": 3, "f": 1.5})
    assert rendered == "x-3-1.5"


def test_render_reports_all_missing_variables_sorted() -> None:
    with pytest.raises(PromptTemplateValidationError, match="Missing template variables: a, b"):
        render_prompt_template("{{b}} {{a}} {{c}}", {"c": "ok", "b": None})


def test_validate_variable_names_rejects_invalid() -> None:
    validate_variable_names({"ok_1", "_x"})
    with pytest.raises(PromptTemplateValidationError, match="Invalid variable name '1bad'"):
        validate_variable_names({"fine", "1bad"})


def test_build_schema_from_variables() -> None:
    schema = build_schema_from_variables(
        [
            {"name": " topic "},
            {"name": "tone", "required": False},
            {"name": "  "},
            {"name": None},
        ]
    )
    assert schema == {
        "type": "object",
        "properties": {"topic": {"type": "string"}, "tone": {"type": "string"}},
        "additionalProperties": False,
        "required": ["topic"],
    }
    optional_only = build_schema_from_variables([{"name": "a", "required": False}])
    assert "required" not in optional_only


def test_validate_definition_accepts_valid_and_uses_defaults() -> None:
    _validate()
    _validate(
        variables=[{"name": "name", "default": "Bob"}],
        preview_context={},
        variable_schema={"type": "object", "properties": {"name": {}}, "required": ["name"]},
    )
    _validate(variable_schema={"properties": None, "required": None})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"content": "   "}, "must not be blank"),
        ({"variables": [{"name": "name"}, {"name": " "}]}, "Variable names must not be blank"),
        ({"variables": [{"name": "bad-name"}], "content": "x"}, "Invalid variable name"),
        ({"variables": [{"name": "other"}]}, "Template variables are not declared: name"),
        ({"variable_schema": {"type": "array"}}, "must be an object schema"),
        ({"variable_schema": {"properties": []}}, "properties must be an object"),
        (
            {"variable_schema": {"properties": {"ghost": {}, "name": {}}}},
            "references undeclared variables: ghost",
        ),
        ({"variable_schema": {"required": "name"}}, "required must be a list"),
        (
            {"variable_schema": {"required": ["name", "zzz"]}},
            "requires undeclared variables: zzz",
        ),
        (
            {"variables": [{"name": "name", "default": None}], "preview_context": {}},
            "Preview context is missing template variables: name",
        ),
    ],
)
def test_validate_definition_rejections(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(PromptTemplateValidationError, match=message):
        _validate(**overrides)
