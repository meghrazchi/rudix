"""Organization embedding generations end to end (1.1.0, R11-08).

Real ingestion task bodies, ``QdrantService``, and ``EmbeddingService`` on the in-memory
Qdrant client: a generation switch, mixed-state queries while it builds, activation and
purge, a second switch, superseded builds, deletes, and organization isolation.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    IngestionEnv,
    Seeded,
    ingestion_env,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from vector_index_support import OLD_MODEL, VectorIndexEnv, make_vector_index_env

from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.vector_index.repositories import generations as platform_repo
from app.domains.vector_index.services import org_embedding_service, org_index_service
from app.domains.vector_index.services import org_reindex_service as builder
from app.models.document import Document
from app.models.org_embedding_generation import (
    OrgEmbeddingGeneration,
    OrgEmbeddingGenerationDocument,
)
from app.models.vector_index import VectorIndexGenerationDocument
from app.workers import vector_index_tasks

pytestmark = pytest.mark.isolation

ORG_MODEL = "gemini-org-embed"
ORG_SIZE = 6
SECOND_MODEL = "openai-org-embed"
SECOND_SIZE = 5


class AnyKeyResolver:
    async def resolve(self, ctx: Any, provider: str) -> Any:
        from app.domains.ai.providers.context import CredentialSource
        from app.domains.ai.providers.credential_resolver import (
            ResolvedCredential,
            ResolvedRoute,
        )

        return ResolvedRoute(
            credential=ResolvedCredential(provider=provider, source=CredentialSource.organization),
            state=None,
        )


@pytest.fixture
def vi(
    ingestion_env: IngestionEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    for env in make_vector_index_env(ingestion_env, monkeypatch):
        env.provider.sizes.update({ORG_MODEL: ORG_SIZE, SECOND_MODEL: SECOND_SIZE})
        monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
        monkeypatch.setattr(settings, "gemini_embedding_models", f"{ORG_MODEL}:{ORG_SIZE}")
        monkeypatch.setattr(settings, "openai_embedding_models", f"{SECOND_MODEL}:{SECOND_SIZE}")
        monkeypatch.setattr(settings, "org_embedding_retire_grace_seconds", 60)
        monkeypatch.setattr(
            org_index_service, "provider_for", lambda _key, provider=env.provider: provider
        )
        monkeypatch.setattr(org_embedding_service, "_resolver", AnyKeyResolver)
        org_index_service.registry.invalidate()
        yield env
        org_index_service.registry.invalidate()


def _add_document(vi: VectorIndexEnv, seeded: Seeded, task_id: str) -> Seeded:
    """A second document in the organization of ``seeded``, processed to indexed."""

    async def _create() -> UUID:
        async with vi.env.factory() as session:
            document = Document(
                organization_id=seeded.organization_id,
                uploaded_by_user_id=seeded.user_id,
                filename="second.txt",
                file_type="txt",
                storage_bucket="documents",
                storage_object_key=f"uploads/{seeded.organization_id}/{uuid4()}.txt",
                status="uploaded",
            )
            session.add(document)
            await session.commit()
            return document.id

    added = Seeded(
        organization_id=seeded.organization_id,
        user_id=seeded.user_id,
        document_id=vi.run(_create()),
    )
    vi.process(added, task_id)
    return added


def _request(vi: VectorIndexEnv, seeded: Seeded, provider: str, model: str) -> Any:
    async def _go() -> Any:
        with tenant_context_scope(seeded.organization_id):
            async with vi.env.factory() as session:
                row = await org_embedding_service.request_change(
                    session,
                    organization_id=seeded.organization_id,
                    provider=provider,
                    model=model,
                    actor_user_id=seeded.user_id,
                )
                await session.commit()
                org_index_service.registry.invalidate(seeded.organization_id)
                return row

    return vi.run(_go())


def _build(vi: VectorIndexEnv, seeded: Seeded, row: Any, **kwargs: Any) -> Any:
    return vi.run(
        vector_index_tasks.run_org_build(
            organization_id=seeded.organization_id, generation_id=row.id, **kwargs
        )
    )


def _rows(vi: VectorIndexEnv, org: UUID) -> dict[int, OrgEmbeddingGeneration]:
    async def _read() -> dict[int, OrgEmbeddingGeneration]:
        async with vi.env.factory() as session:
            rows = await session.execute(
                select(OrgEmbeddingGeneration).where(OrgEmbeddingGeneration.organization_id == org)
            )
            return {row.generation: row for row in rows.scalars()}

    return vi.run(_read())


def _org_points(vi: VectorIndexEnv, collection: str, org: UUID) -> dict[str, Any]:
    return {
        key: point
        for key, point in vi.client.points(collection).items()
        if point.payload["organization_id"] == str(org)
    }


def _query_target(vi: VectorIndexEnv, org: UUID) -> tuple[str, str, int, int]:
    """(model, collection, size, embedded vector size) a query of ``org`` uses."""

    async def _go() -> tuple[str, str, int, int]:
        with tenant_context_scope(org):
            service = QueryRetrievalService(embedding_provider=vi.provider)
            await service.refresh_index_target()
            vector, _ = await service.embed_query(question="annual leave")
            return (
                service.embedding_model,
                service.search_collection(vector),
                service.vector_size,
                len(vector),
            )

    return vi.run(_go())


def _search(vi: VectorIndexEnv, org: UUID) -> list[Any]:
    async def _go() -> list[Any]:
        with tenant_context_scope(org):
            service = QueryRetrievalService(embedding_provider=vi.provider)
            result = await service.embed_and_retrieve(
                question="annual leave",
                organization_id=org,
                document_ids=None,
                initial_top_k=5,
            )
            return result.candidates

    return vi.run(_go())


def test_generation_switch_with_mixed_state_queries(
    vi: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without the title in the input, equal texts of two documents share their vectors.
    monkeypatch.setattr(settings, "embedding_context_header_enabled", False)
    a1 = vi.seed_indexed("a1")
    b1 = vi.seed_indexed("b1")
    platform = settings.qdrant_collection
    org_a, org_b = a1.organization_id, b1.organization_id

    row = _request(vi, a1, "gemini", ORG_MODEL)
    assert row.state == "building" and row.collection_name.endswith(f"_d{ORG_SIZE}")

    # While the generation builds, queries use the platform index and model.
    assert _query_target(vi, org_a) == (
        OLD_MODEL,
        platform,
        settings.qdrant_vector_size,
        settings.qdrant_vector_size,
    )
    # A document ingested during the build goes to the current (platform) index.
    a2 = _add_document(vi, a1, "a2")
    assert vi.points(platform, a2)

    partial = _build(vi, a1, row, max_pages=1)
    assert not partial.finished and partial.documents_written == 2
    assert _query_target(vi, org_a)[0] == OLD_MODEL  # not active until complete
    progress = _build(vi, a1, row)
    assert progress.activated and progress.documents_written == 0
    org_points = _org_points(vi, row.collection_name, org_a)
    assert len(org_points) == vi.chunk_count(a1) + vi.chunk_count(a2)
    assert {p.payload["embedding_model"] for p in org_points.values()} == {ORG_MODEL}
    assert {len(p.vector) for p in org_points.values()} == {ORG_SIZE}
    assert not _org_points(vi, row.collection_name, org_b)
    reasons = [(e.metadata_json or {}).get("reason") for e in vi.usage_events()]
    # a2 has a1's text: its vectors are reused from the target, so only a1 is charged.
    assert reasons.count("org_embedding_reindex") == 1

    # After the switch: the organization's own model and collection.
    model, collection, size, embedded = _query_target(vi, org_a)
    assert (model, collection, size, embedded) == (
        ORG_MODEL,
        row.collection_name,
        ORG_SIZE,
        ORG_SIZE,
    )
    assert {c.document_id for c in _search(vi, org_a)} == {a1.document_id, a2.document_id}
    # Organization B is untouched (isolation).
    assert _query_target(vi, org_b)[:2] == (OLD_MODEL, platform)
    assert {c.document_id for c in _search(vi, org_b)} == {b1.document_id}

    # The organization's platform points stay readable during the grace period.
    assert vi.points(platform, a1)

    # Ingestion now writes only to the organization's generation.
    vi.process(a1, "a1-again", force=True)
    assert len(_org_points(vi, row.collection_name, org_a)) == len(org_points)

    # Purge after the grace period: platform points of A go, B's stay.
    purged = vi.run(
        builder.purge_expired(
            organization_id=org_a,
            qdrant_service=_qdrant(),
            now=builder.now_utc() + timedelta(seconds=61),
        )
    )
    assert platform in purged
    assert not _org_points(vi, platform, org_a)
    assert vi.points(platform, b1)
    assert _rows(vi, org_a)[1].platform_purge_after is None

    # Deleting a document removes it from the organization's collection.
    from app.workers.ingestion import deletion

    vi.env.monkeypatch.setattr(deletion, "_delete_objects_by_prefix", lambda **_: 0)
    assert vi.points(row.collection_name, a2)
    vi.delete(a2)
    assert not vi.points(row.collection_name, a2)


def _qdrant() -> Any:
    from app.workers.ingestion.deps import current_deps

    return current_deps().qdrant_service


def test_platform_build_leaves_out_organizations_with_their_own_index(vi: VectorIndexEnv) -> None:
    a1 = vi.seed_indexed("a1")
    b1 = vi.seed_indexed("b1")
    row = _request(vi, a1, "gemini", ORG_MODEL)
    _build(vi, a1, row)

    async def _read() -> tuple[int, int, list[Any], int]:
        async with vi.env.factory() as session:
            total = await platform_repo.count_indexed_documents(session)
            expected = await platform_repo.expected_points(
                session, index_versions=settings.active_index_versions
            )
            page = await platform_repo.documents_page(session, after=None, limit=10)
            rows = await session.execute(
                select(VectorIndexGenerationDocument).where(
                    VectorIndexGenerationDocument.organization_id == a1.organization_id
                )
            )
            return total, expected, page, len(list(rows.scalars()))

    total, expected, page, platform_rows = vi.run(_read())
    assert total == 1 and expected == vi.chunk_count(b1)
    assert [doc.id for doc in page] == [b1.document_id]
    assert platform_rows == 0


def test_alias_mode_drops_the_organization_from_a_building_platform_generation(
    vi: VectorIndexEnv,
) -> None:
    a1 = vi.seed_indexed("a1")
    platform_gen = vi.adopt_and_register()
    vi.build()  # the platform building generation now holds a1
    assert vi.points(platform_gen.collection_name, a1)
    vi.configure_model(OLD_MODEL, settings.qdrant_vector_size)

    row = _request(vi, a1, "gemini", ORG_MODEL)
    assert _build(vi, a1, row).activated

    assert not vi.points(platform_gen.collection_name, a1)


def test_second_switch_retires_and_purges_the_first(vi: VectorIndexEnv) -> None:
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    first = _request(vi, a1, "gemini", ORG_MODEL)
    _build(vi, a1, first)
    second = _request(vi, a1, "openai", SECOND_MODEL)

    # Mixed state: the first generation serves until the second is complete.
    assert _query_target(vi, org)[0] == ORG_MODEL
    _build(vi, a1, second)
    rows = _rows(vi, org)
    assert (rows[1].state, rows[2].state) == ("retired", "active")
    assert _query_target(vi, org)[:3] == (SECOND_MODEL, second.collection_name, SECOND_SIZE)

    # A vector embedded with the retired model still finds the retired collection.
    async def _fallback() -> str:
        with tenant_context_scope(org):
            service = QueryRetrievalService(embedding_provider=vi.provider)
            await service.refresh_index_target()
            return service.search_collection([0.0] * ORG_SIZE)

    assert vi.run(_fallback()) == first.collection_name

    later = builder.now_utc() + timedelta(seconds=61)
    purged = vi.run(builder.purge_expired(organization_id=org, qdrant_service=_qdrant(), now=later))
    assert first.collection_name in purged
    assert not _org_points(vi, first.collection_name, org)
    assert _rows(vi, org)[1].state == "dropped"
    # Nothing left to purge.
    assert (
        vi.run(builder.purge_expired(organization_id=org, qdrant_service=_qdrant(), now=later))
        == []
    )


def test_switch_back_keeps_a_collection_in_use(vi: VectorIndexEnv) -> None:
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    first = _request(vi, a1, "gemini", ORG_MODEL)
    _build(vi, a1, first)
    second = _request(vi, a1, "openai", SECOND_MODEL)
    _build(vi, a1, second)
    third = _request(vi, a1, "gemini", ORG_MODEL)
    assert third.collection_name == first.collection_name
    _build(vi, a1, third)

    later = builder.now_utc() + timedelta(seconds=61)
    vi.run(builder.purge_expired(organization_id=org, qdrant_service=_qdrant(), now=later))

    rows = _rows(vi, org)
    assert (rows[1].state, rows[2].state, rows[3].state) == ("dropped", "dropped", "active")
    # Generation 1 was retired into the collection generation 3 uses: its points stay.
    assert len(_org_points(vi, first.collection_name, org)) == vi.chunk_count(a1)
    assert not _org_points(vi, second.collection_name, org)


def test_reingested_document_is_rebuilt_and_superseded_builds_stop(vi: VectorIndexEnv) -> None:
    a1 = vi.seed_indexed("a1")
    org = a1.organization_id
    row = _request(vi, a1, "gemini", ORG_MODEL)
    assert not _build(vi, a1, row, max_pages=0).finished

    async def _record() -> None:
        async with vi.env.factory() as session, session.begin():
            session.add(
                OrgEmbeddingGenerationDocument(
                    generation_id=row.id,
                    organization_id=org,
                    document_id=a1.document_id,
                    point_count=1,
                )
            )

    vi.run(_record())
    org_index_service.registry.invalidate()
    vi.process(a1, "a1-again", force=True)

    async def _rows_for_doc() -> int:
        async with vi.env.factory() as session:
            found = await session.execute(
                select(OrgEmbeddingGenerationDocument).where(
                    OrgEmbeddingGenerationDocument.generation_id == row.id
                )
            )
            return len(list(found.scalars()))

    assert vi.run(_rows_for_doc()) == 0  # forgotten: the build writes it again

    newer = _request(vi, a1, "openai", SECOND_MODEL)
    skipped = _build(vi, a1, row)
    assert skipped.finished and skipped.skipped_reason == "not_building"
    assert _rows(vi, org)[1].error_code == "superseded"
    assert _build(vi, a1, newer).activated


def test_tasks_reenqueue_activate_and_schedule_the_purge(
    vi: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.workers.base_task import TransientTaskError

    a1 = vi.seed_indexed("a1")
    row = _request(vi, a1, "gemini", ORG_MODEL)
    builds: list[dict[str, Any]] = []
    purges: list[tuple[dict[str, Any], int]] = []
    monkeypatch.setattr(
        vector_index_tasks.build_org_embedding_index,
        "apply_async",
        lambda kwargs=None, **_: builds.append(kwargs or {}),
    )
    monkeypatch.setattr(
        vector_index_tasks.purge_org_embedding_index,
        "apply_async",
        lambda kwargs=None, countdown=0, **_: purges.append((kwargs or {}, countdown)),
    )
    kwargs = {"organization_id": str(a1.organization_id), "generation_id": str(row.id)}

    first = vector_index_tasks.build_org_embedding_index.run(**kwargs, max_pages=1)
    assert first["finished"] is False and builds == [{**kwargs, "max_pages": 1}]
    done = vector_index_tasks.build_org_embedding_index.run(**kwargs)
    assert done["activated"] is True
    # The first purge runs once the state caches expired (VECTOR_INDEX_REGISTRY_CACHE_SECONDS
    # is 0 here), to reconcile documents a stale ingestion worker wrote to the left index.
    assert purges == [({"organization_id": kwargs["organization_id"]}, 1)]
    # A redelivery after activation does nothing.
    again = vector_index_tasks.build_org_embedding_index.run(**kwargs)
    assert again["skipped_reason"] == "not_building" and len(purges) == 1

    # Still in the grace period: nothing purged, the task waits for the platform purge.
    assert vector_index_tasks.purge_org_embedding_index.run(
        organization_id=kwargs["organization_id"]
    ) == {"purged": 0, "rescheduled": True, "reconciled": 0, "held": False}
    assert len(purges) == 2 and 1 < purges[1][1] <= 62

    second = _request(vi, a1, "openai", SECOND_MODEL)

    async def _short(*_: Any, **__: Any) -> int:
        return 0

    monkeypatch.setattr(builder, "_count_target", _short)
    with pytest.raises(TransientTaskError):
        vector_index_tasks.build_org_embedding_index.run(
            organization_id=kwargs["organization_id"], generation_id=str(second.id)
        )
    assert _rows(vi, a1.organization_id)[2].state == "building"  # retried, not failed
