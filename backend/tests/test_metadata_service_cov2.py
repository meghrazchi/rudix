"""Coverage round 2 for the metadata taxonomy service (value coercion and validation)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.domains.metadata.services import metadata_service as ms
from app.domains.metadata.services.metadata_service import MetadataService

ORG = uuid4()
DOC = uuid4()


def _field(field_type: str, **kwargs: Any) -> Any:
    data: dict[str, Any] = {
        "id": uuid4(),
        "name": "Region",
        "field_type": field_type,
        "allowed_values": None,
        "is_active": True,
        "is_required": False,
    }
    data.update(kwargs)
    return SimpleNamespace(**data)


def _row(field_type: str, text: str | None = None, json_value: Any = None) -> Any:
    return SimpleNamespace(
        field=SimpleNamespace(field_type=field_type),
        value_text=text,
        value_json=json_value,
        field_id=uuid4(),
    )


def test_serialize_value_by_field_type() -> None:
    assert ms._serialize_value(_field("text"), None) == (None, None)
    assert ms._serialize_value(_field("text"), 5) == ("5", None)
    assert ms._serialize_value(_field("date"), "2026-01-01") == ("2026-01-01", None)
    assert ms._serialize_value(_field("boolean"), True) == ("true", None)
    assert ms._serialize_value(_field("number"), "3.5") == ("3.5", None)
    select = _field("select", allowed_values=["EU", "US"])
    assert ms._serialize_value(select, "EU") == ("EU", None)
    multi = _field("multi_select", allowed_values=["EU", "US"])
    assert ms._serialize_value(multi, ["EU", "US"]) == (None, ["EU", "US"])


@pytest.mark.parametrize(
    ("field_type", "value", "fragment"),
    [
        ("multi_select", "EU", "expects a list of strings"),
        ("boolean", "yes", "expects a boolean"),
        ("number", "abc", "expects a numeric"),
        ("number", [1], "expects a numeric"),
    ],
)
def test_serialize_value_rejects_wrong_types(field_type: str, value: Any, fragment: str) -> None:
    with pytest.raises(HTTPException) as exc:
        ms._serialize_value(_field(field_type), value)
    assert exc.value.status_code == 422
    assert fragment in exc.value.detail


def test_allowed_values_are_enforced_for_select_fields() -> None:
    select = _field("select", allowed_values=["EU"])
    with pytest.raises(HTTPException) as exc:
        ms._serialize_value(select, "US")
    assert exc.value.status_code == 422
    assert "Value 'US' is not in the allowed values" in exc.value.detail
    multi = _field("multi_select", allowed_values=["EU"])
    with pytest.raises(HTTPException):
        ms._serialize_value(multi, ["EU", "US"])
    # a select field without an allow-list, and non-select types, accept anything
    ms._validate_allowed(_field("select"), "anything")
    ms._validate_allowed(_field("text", allowed_values=["x"]), "anything")


def test_deserialize_value_by_field_type() -> None:
    assert ms._deserialize_value(_row("multi_select", json_value=["a"])) == ["a"]
    assert ms._deserialize_value(_row("multi_select")) == []
    assert ms._deserialize_value(_row("boolean")) is None
    assert ms._deserialize_value(_row("boolean", "TRUE")) is True
    assert ms._deserialize_value(_row("boolean", "false")) is False
    assert ms._deserialize_value(_row("number")) is None
    assert ms._deserialize_value(_row("number", "4.0")) == 4
    assert isinstance(ms._deserialize_value(_row("number", "4.0")), int)
    assert ms._deserialize_value(_row("number", "4.5")) == 4.5
    assert ms._deserialize_value(_row("number", "not-a-number")) == "not-a-number"
    assert ms._deserialize_value(_row("text", "hello")) == "hello"
    assert MetadataService().deserialize(_row("text", "hi")) == "hi"


def test_check_required_fields_and_tag_suggestions() -> None:
    service = MetadataService()
    required = _field("text", name="Owner", is_required=True)
    optional = _field("text", name="Notes")
    satisfied = _field("text", name="Region", is_required=True)
    values = [SimpleNamespace(field_id=satisfied.id)]
    assert service.check_required_fields([required, optional, satisfied], values) == ["Owner"]  # type: ignore[arg-type]

    select = _field("select", allowed_values=["Europe", "eu-west", "US"])
    assert service.build_tag_suggestions(select, "eu") == ["Europe", "eu-west"]
    assert service.build_tag_suggestions(select, "", limit=2) == ["Europe", "eu-west"]
    assert service.build_tag_suggestions(_field("text", allowed_values=["a"]), "a") == []
    assert service.build_tag_suggestions(_field("select"), "a") == []


class _DocumentRepo:
    def __init__(self, document: Any) -> None:
        self.document = document

    async def get_document(self, db: Any, **_: Any) -> Any:
        return self.document


class _FieldRepo:
    def __init__(self, fields: dict[Any, Any]) -> None:
        self.fields = fields

    async def get(self, db: Any, *, field_id: Any, organization_id: Any) -> Any:
        assert organization_id == ORG
        return self.fields.get(field_id)


class _ValueRepo:
    def __init__(self, existing: Any = None) -> None:
        self.existing = existing
        self.upserts: list[dict[str, Any]] = []
        self.audits: list[dict[str, Any]] = []

    async def get_value(self, db: Any, **_: Any) -> Any:
        return self.existing

    async def upsert_value(self, db: Any, **kwargs: Any) -> Any:
        self.upserts.append(kwargs)
        return SimpleNamespace(**kwargs)

    async def write_audit(self, db: Any, **kwargs: Any) -> None:
        self.audits.append(kwargs)


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    document: Any,
    fields: dict[Any, Any],
    values: _ValueRepo,
) -> None:
    monkeypatch.setattr(ms, "_document_repo", _DocumentRepo(document))
    monkeypatch.setattr(ms, "_field_repo", _FieldRepo(fields))
    monkeypatch.setattr(ms, "_doc_repo", values)


async def test_validate_and_save_rejects_foreign_document(monkeypatch: pytest.MonkeyPatch) -> None:
    values = _ValueRepo()
    _install(monkeypatch, document=None, fields={}, values=values)
    with pytest.raises(HTTPException) as exc:
        await MetadataService().validate_and_save_document_values(
            object(),  # type: ignore[arg-type]
            document_id=DOC,
            organization_id=ORG,
            values=[{"field_id": str(uuid4()), "value": "x"}],
            changed_by_id=None,
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "Document not found"
    assert values.upserts == []


async def test_validate_and_save_rejects_unknown_or_inactive_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inactive = _field("text", is_active=False)
    values = _ValueRepo()
    _install(monkeypatch, document=object(), fields={inactive.id: inactive}, values=values)
    for field_id in (inactive.id, uuid4()):
        with pytest.raises(HTTPException) as exc:
            await MetadataService().validate_and_save_document_values(
                object(),  # type: ignore[arg-type]
                document_id=DOC,
                organization_id=ORG,
                values=[{"field_id": str(field_id), "value": "x"}],
                changed_by_id=None,
            )
        assert exc.value.status_code == 404
        assert "not found" in exc.value.detail
    assert values.upserts == []


async def test_validate_and_save_upserts_and_audits_old_and_new_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text_field = _field("text")
    multi_field = _field("multi_select", allowed_values=["EU", "US"])
    values = _ValueRepo(existing=SimpleNamespace(value_text="old", value_json=None))
    _install(
        monkeypatch,
        document=object(),
        fields={text_field.id: text_field, multi_field.id: multi_field},
        values=values,
    )
    changed_by = uuid4()
    results = await MetadataService().validate_and_save_document_values(
        object(),  # type: ignore[arg-type]
        document_id=DOC,
        organization_id=ORG,
        values=[
            {"field_id": str(text_field.id), "value": "new"},
            {"field_id": str(multi_field.id), "value": ["EU"]},
            {"field_id": str(text_field.id)},
        ],
        changed_by_id=changed_by,
        action="bulk",
    )
    assert len(results) == 3
    assert values.upserts[0]["value_text"] == "new"
    assert values.upserts[1]["value_json"] == ["EU"]
    assert values.upserts[2]["value_text"] is None
    assert values.audits[0]["old_value"] == "old"
    assert values.audits[0]["new_value"] == "new"
    assert values.audits[1]["new_value"] == '["EU"]'
    assert values.audits[2]["new_value"] is None
    assert all(a["action"] == "bulk" and a["changed_by_id"] == changed_by for a in values.audits)

    json_existing = _ValueRepo(existing=SimpleNamespace(value_text=None, value_json=["US"]))
    _install(
        monkeypatch, document=object(), fields={multi_field.id: multi_field}, values=json_existing
    )
    await MetadataService().validate_and_save_document_values(
        object(),  # type: ignore[arg-type]
        document_id=DOC,
        organization_id=ORG,
        values=[{"field_id": str(multi_field.id), "value": ["EU"]}],
        changed_by_id=None,
    )
    assert json_existing.audits[0]["old_value"] == '["US"]'
    assert json_existing.audits[0]["action"] == "set"
