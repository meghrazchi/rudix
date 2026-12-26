"""R18-04: expected_sources survive an id remap import without turning stale."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

from app.domains.evaluations.services.dataset_health import reference_of
from app.domains.portability.registry import get_entry
from app.domains.portability.services.apply.ids import IdMapper


def _mapped(table: str, column: str, value: object, ids: IdMapper) -> object:
    rule = get_entry(table).rule_for(column)
    for ref in rule.json_refs:
        value = ids.json_value(value, ref.path, ref.target_table)
    return value


def test_remapped_sources_match_the_remapped_current_version() -> None:
    new_org = uuid4()
    ids = IdMapper("remap", new_org, {})
    doc, version, chunk = uuid4(), uuid4(), uuid4()
    sources = [
        {
            "document_id": str(doc),
            "document_version_id": str(version),
            "chunk_id": str(chunk),
            "page_number": 2,
        }
    ]
    out = _mapped("evaluation_questions", "expected_sources", sources, ids)
    new_doc = ids.row_id(doc)
    assert out[0]["document_id"] == str(new_doc)  # type: ignore[index]
    assert out[0]["document_version_id"] == str(ids.row_id(version))  # type: ignore[index]
    assert out[0]["chunk_id"] == str(ids.row_id(chunk))  # type: ignore[index]
    question = SimpleNamespace(
        id=uuid4(), expected_sources=out, expected_document_id=None, expected_page_number=None
    )
    document = SimpleNamespace(
        organization_id=new_org,
        status="indexed",
        current_version_id=ids.row_id(version),
    )
    health = reference_of(question, {UUID(str(new_doc)): document}, new_org)  # type: ignore[arg-type]
    assert not health.stale and not health.missing


def test_snapshot_questions_follow_the_remap() -> None:
    new_org = uuid4()
    ids = IdMapper("remap", new_org, {})
    doc, version = uuid4(), uuid4()
    snapshot = {
        "questions": [
            {
                "id": str(uuid4()),
                "expected_sources": [
                    {"document_id": str(doc), "document_version_id": str(version)}
                ],
            }
        ]
    }
    out = _mapped("evaluation_dataset_versions", "snapshot", snapshot, ids)
    source = out["questions"][0]["expected_sources"][0]  # type: ignore[index]
    assert source["document_id"] == str(ids.row_id(doc))
    assert source["document_version_id"] == str(ids.row_id(version))
