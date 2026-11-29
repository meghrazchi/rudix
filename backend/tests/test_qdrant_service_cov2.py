"""Input validation and registry-driven write targets of ``QdrantService``."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.domains.documents.services import qdrant_service
from app.domains.documents.services.qdrant_service import QdrantService
from app.domains.vector_index.services.generation_service import registry


def test_batch_size_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        QdrantService(batch_size=0)
    assert QdrantService(batch_size=1).batch_size == 1


def test_point_ids_are_stable_uuids_and_need_an_index_version() -> None:
    document_id = uuid4()
    first = QdrantService.build_point_id(
        document_id=document_id, chunk_index=3, index_version=" v1 "
    )
    again = QdrantService.build_point_id(document_id=document_id, chunk_index=3, index_version="v1")
    other = QdrantService.build_point_id(document_id=document_id, chunk_index=4, index_version="v1")
    assert first == again != other
    assert str(UUID(first)) == first
    with pytest.raises(ValueError, match="index_version is required"):
        QdrantService.build_point_id(document_id=document_id, chunk_index=0, index_version="  ")


@pytest.mark.parametrize(
    ("point_id", "valid"),
    [
        ("", False),
        ("   ", False),
        ("12345", True),
        (" 7 ", True),
        (str(uuid4()), True),
        ("not-a-point", False),
        ("12a", False),
    ],
)
def test_qdrant_point_id_validation(point_id: str, valid: bool) -> None:
    assert QdrantService._is_valid_qdrant_point_id(point_id) is valid


def test_write_targets_follow_the_cached_registry_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = SimpleNamespace(
        write_targets=[
            SimpleNamespace(collection_name="gen_active"),
            SimpleNamespace(collection_name="gen_building"),
        ]
    )
    monkeypatch.setattr(registry, "cached", lambda: snapshot)
    assert qdrant_service.resolve_write_targets() == ["gen_active", "gen_building"]


async def test_upsert_with_no_chunks_is_a_noop() -> None:
    result = await QdrantService().upsert_chunks(
        organization_id=uuid4(),
        user_id=uuid4(),
        document_id=uuid4(),
        filename="a.pdf",
        file_type="pdf",
        chunks=[],
        vectors_by_chunk_id={},
    )
    assert (result.point_ids_by_chunk_id, result.upserted_count, result.batch_count) == ({}, 0, 0)


async def test_upsert_rejects_chunks_without_a_vector() -> None:
    chunk = SimpleNamespace(id=uuid4(), qdrant_point_id=None)
    with pytest.raises(ValueError, match="missing embedding vector for chunk"):
        await QdrantService().upsert_chunks(
            organization_id=uuid4(),
            user_id=uuid4(),
            document_id=uuid4(),
            filename="a.pdf",
            file_type="pdf",
            chunks=[chunk],  # type: ignore[list-item]
            vectors_by_chunk_id={},
        )
