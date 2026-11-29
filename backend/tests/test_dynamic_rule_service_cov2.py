"""Dynamic collection rules: schema validation, clause building, preview and refresh."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.collections.services import dynamic_rule_service as drs
from app.domains.collections.services.dynamic_rule_service import (
    DynamicRuleService,
    DynamicRuleValidationError,
)
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document

service = DynamicRuleService()


def _rule(*conditions: dict, logic: str = "and") -> dict:
    return {"logic": logic, "conditions": list(conditions)}


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        ({"logic": "xor", "conditions": [{}]}, "logic"),
        ({"logic": "and", "conditions": []}, "non-empty list"),
        (
            _rule(*[{"field": "status", "operator": "eq", "value": "x"}] * 21),
            "must not exceed",
        ),
        (_rule({"field": "nope", "operator": "eq", "value": "x"}), "not a supported rule field"),
        (_rule({"field": "tags", "operator": "eq", "value": "x"}), "allowed: contains"),
        (_rule({"field": "status", "operator": "eq", "value": None}), "must not be null"),
        (_rule({"field": "status", "operator": "in", "value": []}), "non-empty list"),
        (_rule({"field": "status", "operator": "in", "value": "x"}), "non-empty list"),
        (_rule({"field": "tags", "operator": "contains", "value": ""}), "non-empty string"),
        (_rule({"field": "status", "operator": "neq", "value": 3}), "non-empty string"),
    ],
)
def test_validate_rejects_bad_rules(schema: dict, message: str) -> None:
    with pytest.raises(DynamicRuleValidationError, match=message):
        service.validate(schema)


def test_validate_accepts_valid_rule() -> None:
    service.validate(
        _rule(
            {"field": "file_type", "operator": "in", "value": ["pdf"]},
            {"field": "tags", "operator": "not_contains", "value": "draft"},
            logic="or",
        )
    )


def test_unknown_operator_for_column_field_is_rejected_when_unvalidated() -> None:
    with pytest.raises(DynamicRuleValidationError, match="Unknown operator: contains"):
        drs._build_condition_clause({"field": "status", "operator": "contains", "value": "x"})


async def _seed(session: AsyncSession) -> tuple[object, dict[str, Document]]:
    org, other = uuid4(), uuid4()
    docs: dict[str, Document] = {}
    specs = [
        ("pdf-draft", org, "pdf", "draft,hr", "indexed"),
        ("pdf-final", org, "pdf", "final", "indexed"),
        ("txt", org, "txt", None, "failed"),
        ("foreign", other, "pdf", "draft", "indexed"),
    ]
    for key, organization, file_type, tags, status in specs:
        doc = Document(
            organization_id=organization,
            uploaded_by_user_id=uuid4(),
            filename=f"{key}.{file_type}",
            file_type=file_type,
            storage_bucket="b",
            storage_object_key=f"k/{key}",
            tags=tags,
            status=status,
        )
        session.add(doc)
        docs[key] = doc
    await session.commit()
    return org, docs


async def test_evaluate_covers_every_operator_and_is_org_scoped(db_session: AsyncSession) -> None:
    org, docs = await _seed(db_session)

    async def ids(rule: dict) -> set[object]:
        found = await service.evaluate_document_ids(
            db_session,
            organization_id=org,
            rule_schema=rule,  # type: ignore[arg-type]
        )
        return set(found)

    pdf_id, txt_id = docs["pdf-draft"].id, docs["txt"].id
    assert await ids(_rule({"field": "file_type", "operator": "neq", "value": "pdf"})) == {txt_id}
    assert await ids(_rule({"field": "status", "operator": "in", "value": ["failed"]})) == {txt_id}
    assert await ids(_rule({"field": "status", "operator": "not_in", "value": ["failed"]})) == {
        pdf_id,
        docs["pdf-final"].id,
    }
    assert await ids(_rule({"field": "tags", "operator": "contains", "value": "draft"})) == {pdf_id}
    # ``not_contains`` is NULL-safe only through SQL semantics: the untagged row is excluded.
    assert await ids(_rule({"field": "tags", "operator": "not_contains", "value": "draft"})) == {
        docs["pdf-final"].id
    }
    either = _rule(
        {"field": "file_type", "operator": "eq", "value": "txt"},
        {"field": "tags", "operator": "contains", "value": "final"},
        logic="or",
    )
    assert await ids(either) == {txt_id, docs["pdf-final"].id}
    assert docs["foreign"].id not in await ids(
        _rule({"field": "file_type", "operator": "eq", "value": "pdf"})
    )


async def test_preview_caps_limit_and_reports_total(db_session: AsyncSession) -> None:
    org, _ = await _seed(db_session)
    rule = _rule({"field": "file_type", "operator": "eq", "value": "pdf"})
    page, total = await service.preview(
        db_session,
        organization_id=org,
        rule_schema=rule,
        limit=1,  # type: ignore[arg-type]
    )
    assert total == 2 and len(page) == 1
    page, total = await service.preview(
        db_session,
        organization_id=org,
        rule_schema=rule,
        limit=10_000,  # type: ignore[arg-type]
    )
    assert total == 2 and len(page) == 2


async def test_refresh_membership_replaces_rows_and_skips_static_collections(
    db_session: AsyncSession,
) -> None:
    org, docs = await _seed(db_session)
    rule = _rule({"field": "file_type", "operator": "eq", "value": "pdf"})
    dynamic = Collection(organization_id=org, name="PDFs", is_dynamic=True, rule_schema=rule)
    static = Collection(organization_id=org, name="Static")
    archived = Collection(
        organization_id=org, name="Old", is_dynamic=True, is_archived=True, rule_schema=rule
    )
    db_session.add_all([dynamic, static, archived])
    await db_session.flush()
    db_session.add(CollectionDocument(collection_id=dynamic.id, document_id=docs["txt"].id))
    await db_session.commit()

    assert await service.refresh_membership(db_session, collection=static) == 0
    no_rule = Collection(organization_id=org, name="NoRule", is_dynamic=True, rule_schema=None)
    assert await service.refresh_membership(db_session, collection=no_rule) == 0

    counts = await service.refresh_all_dynamic(db_session, organization_id=org)  # type: ignore[arg-type]
    assert counts == {str(dynamic.id): 2}
    await db_session.commit()
    members = (
        (
            await db_session.execute(
                select(CollectionDocument.document_id).where(
                    CollectionDocument.collection_id == dynamic.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert set(members) == {docs["pdf-draft"].id, docs["pdf-final"].id}
    assert dynamic.last_rule_evaluated_at is not None
    assert static.last_rule_evaluated_at is None
