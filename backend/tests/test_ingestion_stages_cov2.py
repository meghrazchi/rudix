"""Coverage round 2: small branches of the ingestion stage modules (unit level)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.workers.ingestion.errors import (
    DocumentPipelinePermanentError,
    DocumentPipelineTransientError,
)
from app.workers.ingestion.stages import (
    build_stage,
    chunk_metrics,
    clean_detect,
    embed_generations,
    embed_reuse,
    finalize,
    graph_extract,
    index,
    stage_module,
)
from app.workers.ingestion.stages.base import StageName


class _Result:
    def __init__(self, row: Any = None, rowcount: int = 0) -> None:
        self._row = row
        self.rowcount = rowcount

    def first(self) -> Any:
        return self._row


class _Session:
    def __init__(self, row: Any = None) -> None:
        self.row = row
        self.executed: list[Any] = []
        self.commits = 0
        self.rollbacks = 0

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    def begin(self) -> _Session:
        return self

    async def execute(self, statement: Any) -> _Result:
        self.executed.append(statement)
        return _Result(self.row)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def _ctx(session: _Session | None = None, **kw: Any) -> Any:
    session = session or _Session()
    deps = SimpleNamespace(SessionLocal=lambda: session)
    base: dict[str, Any] = {
        "deps": deps,
        "options": SimpleNamespace(vector_collection=None, record_usage_event=False),
        "metrics": {},
        "document_id": uuid4(),
        "document_id_str": "doc",
        "organization_id": "org",
        "run_id": "run",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_stage_module_and_build_stage() -> None:
    assert stage_module(StageName.finalize) is finalize
    assert build_stage(StageName.index) is not None


@pytest.mark.anyio
async def test_resolve_targets_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    gs = embed_generations.generation_service
    legacy = SimpleNamespace(is_legacy=True)
    live = SimpleNamespace(is_legacy=False)
    ctx = _ctx(organization_id=str(uuid4()))

    async def no_own_targets(organization_id: Any) -> None:
        return None

    # No organization-owned index (R11-08): the shared generations decide.
    monkeypatch.setattr(embed_generations.org_index_service, "write_targets", no_own_targets)
    monkeypatch.setattr(gs, "configured_alias", lambda: None)
    assert await embed_generations.resolve_targets(ctx) is None
    monkeypatch.setattr(gs, "configured_alias", lambda: "alias")

    async def legacy_targets() -> list[Any]:
        return [legacy]

    monkeypatch.setattr(gs, "resolve_write_targets", legacy_targets)
    assert await embed_generations.resolve_targets(ctx) is None

    async def live_targets() -> list[Any]:
        return [legacy, live]

    monkeypatch.setattr(gs, "resolve_write_targets", live_targets)
    assert await embed_generations.resolve_targets(ctx) == [legacy, live]
    own = [SimpleNamespace(is_legacy=False, organization_id=ctx.organization_id)]

    async def own_targets(organization_id: Any) -> list[Any]:
        assert str(organization_id) == ctx.organization_id
        return own

    monkeypatch.setattr(embed_generations.org_index_service, "write_targets", own_targets)
    assert await embed_generations.resolve_targets(ctx) == own
    ctx.options.vector_collection = "eval"
    assert await embed_generations.resolve_targets(ctx) is None


def test_to_metrics_none_and_roundtrip() -> None:
    assert embed_generations.to_metrics(None) is None
    gid = uuid4()
    target = embed_generations.GenerationTarget(
        collection_name="c", embedding_model="m", vector_size=3, generation=2, generation_id=gid
    )
    metrics = embed_generations.to_metrics([target])
    assert metrics is not None and metrics[0]["generation_id"] == str(gid)
    ctx = _ctx(metrics={StageName.embed: {embed_generations.METRICS_KEY: metrics}})
    again = embed_generations.from_metrics(ctx)
    assert again is not None and again[0].generation_id == gid


@pytest.mark.parametrize(
    ("raised", "expected", "code"),
    [
        (
            embed_generations.PermanentEmbeddingError("perm"),
            DocumentPipelinePermanentError,
            "EMBEDDING_FAILED_PERMANENT",
        ),
        (
            embed_generations.TargetDimensionError("dim"),
            DocumentPipelinePermanentError,
            "EMBEDDING_FAILED_PERMANENT",
        ),
        (
            embed_generations.TransientEmbeddingError("slow"),
            DocumentPipelineTransientError,
            "EMBEDDING_FAILED_TRANSIENT",
        ),
        (RuntimeError("qdrant"), DocumentPipelineTransientError, "QDRANT_UPSERT_FAILED"),
    ],
)
@pytest.mark.anyio
async def test_write_primary_other_model_error_mapping(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, expected: type, code: str
) -> None:
    async def boom(**kwargs: Any) -> Any:
        raise raised

    monkeypatch.setattr(embed_generations, "write_rows", boom)
    document = SimpleNamespace(
        organization_id="o", uploaded_by_user_id="u", id="d", filename="f", file_type="pdf"
    )
    ctx = _ctx(
        metrics={StageName.chunk: {"strategy_name": "s", "strategy_version": "1"}},
        deps=SimpleNamespace(qdrant_service=None, embedding_service=None),
    )
    target = SimpleNamespace(embedding_model="m", vector_size=3)
    with pytest.raises(expected) as info:
        await embed_generations.write_primary_other_model(
            ctx,
            document,
            [],
            {},
            target,  # type: ignore[arg-type]
        )
    assert info.value.error_details["code"] == code  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_record_generation_documents_cleanup_failure_deletes_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()

    async def noop(*a: Any, **k: Any) -> None:
        return None

    monkeypatch.setattr(embed_generations, "_forget_unwritten_generations", noop)
    targets = [
        SimpleNamespace(generation_id=uuid4(), collection_name="a", generation=1),
        SimpleNamespace(generation_id=uuid4(), collection_name="b", generation=2),
    ]
    monkeypatch.setattr(embed_generations, "from_metrics", lambda ctx: targets)
    ctx = _ctx(session, metrics={StageName.chunk: {"embeddable_count": 4}})

    async def cleanup(arg: dict[str, Any]) -> int:
        raise RuntimeError("qdrant down")

    document = SimpleNamespace(id=uuid4(), organization_id="o")
    recorded = await embed_generations.record_generation_documents(ctx, document, cleanup)
    assert recorded == 0
    assert len(session.executed) == 1  # the stale generation-document row is deleted


# --- finalize.refinalize ----------------------------------------------------


@pytest.mark.anyio
async def test_refinalize_rolls_back_then_raises_and_flags_lost_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()
    ctx = _ctx(session, metrics={StageName.embed: {}})

    async def failing(*a: Any, **k: Any) -> Any:
        raise RuntimeError("db")

    monkeypatch.setattr(finalize, "_write_document_state", failing)
    with pytest.raises(RuntimeError):
        await finalize.refinalize(ctx)
    assert session.rollbacks == 1

    async def lost(*a: Any, **k: Any) -> None:
        return None

    monkeypatch.setattr(finalize, "_write_document_state", lost)
    with pytest.raises(DocumentPipelineTransientError) as info:
        await finalize.refinalize(ctx)
    assert info.value.error_details["code"] == "STATUS_INDEXED_UPDATE_FAILED"  # type: ignore[attr-defined]
    assert session.commits == 1


# --- index / graph / reuse / clean / chunk metrics --------------------------


@pytest.mark.anyio
async def test_connector_references_skip_paths() -> None:
    session = _Session(row=None)
    chunk = SimpleNamespace()
    plain = SimpleNamespace(connector_external_item_id=None)
    await index._upsert_connector_chunk_references(session, document=plain, chunks=[chunk])
    linked = SimpleNamespace(connector_external_item_id=uuid4(), id=uuid4(), organization_id="o")
    await index._upsert_connector_chunk_references(session, document=linked, chunks=[])
    assert session.executed == []


@pytest.mark.anyio
async def test_connector_references_missing_external_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(row=None)

    async def source_doc(*a: Any, **k: Any) -> Any:
        return object()

    deps = SimpleNamespace(
        connector_repository=SimpleNamespace(get_source_document_for_document=source_doc)
    )
    monkeypatch.setattr(index, "current_deps", lambda: deps)
    linked = SimpleNamespace(connector_external_item_id=uuid4(), id=uuid4(), organization_id="o")
    await index._upsert_connector_chunk_references(session, document=linked, chunks=[object()])
    assert len(session.executed) == 1  # the join query ran, found nothing, and returned


@pytest.mark.anyio
async def test_graph_state_missing_and_present() -> None:
    assert await graph_extract._graph_state(_ctx(_Session(row=None))) == (None, None)
    rid = uuid4()
    state = await graph_extract._graph_state(_ctx(_Session(row=("done", rid))))
    assert state == ("done", str(rid))
    assert await graph_extract._graph_state(_ctx(_Session(row=(None, None)))) == (None, None)


@pytest.mark.anyio
async def test_embed_reuse_lookup_skips_rows_of_another_model() -> None:
    rows = [SimpleNamespace(id=1, embedding_model="other")]
    ctx = _ctx()
    assert await embed_reuse._lookup(ctx, SimpleNamespace(organization_id="o"), "m", rows, {}) == {}


@pytest.mark.anyio
async def test_clean_detect_rejects_empty_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def pages(*a: Any, **k: Any) -> list[Any]:
        return []

    async def document(*a: Any, **k: Any) -> Any:
        return SimpleNamespace(language_override=None, storage_bucket="b")

    monkeypatch.setattr(clean_detect, "read_pages", pages)
    monkeypatch.setattr(clean_detect, "to_sections", lambda p: p)
    # The stage loads the document before cleaning since R15-06 (the docproc job needs it).
    monkeypatch.setattr(clean_detect, "load_document", document)
    monkeypatch.setattr(
        clean_detect, "clean_extracted_sections", lambda s: ([SimpleNamespace(text="")], None)
    )
    with pytest.raises(DocumentPipelinePermanentError) as info:
        await clean_detect.run(_ctx())
    assert info.value.error_details["code"] == "EMPTY_AFTER_CLEANING"  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_log_chunk_completed_reports_detected_language() -> None:
    events: list[dict[str, Any]] = []
    emitted: list[dict[str, Any]] = []

    async def emit_stage(**kwargs: Any) -> None:
        emitted.append(kwargs)

    ctx = _ctx(
        user_id="u",
        log_stage=lambda *a, **k: None,
        recorder=SimpleNamespace(emit_stage=emit_stage),
    )
    ctx.options.profile_source = "default"
    ctx.deps.log_chunking_event = lambda **kw: events.append(kw)
    metrics = {
        "adaptive": {"strategy": "x", "reason_codes": ["r"], "signals": {"language": "de"}},
        "strategy_name": "x",
        "empty_pages": 0,
    }
    chunks = [SimpleNamespace(token_count=10), SimpleNamespace(token_count=20)]
    await chunk_metrics.log_chunk_completed(ctx, SimpleNamespace(), chunks, [], metrics, 5)
    assert events[0]["language"] == "de" and events[0]["avg_tokens"] == 15.0
    assert emitted[0]["outputs"]["metrics"]["language"] == "de"
    assert emitted[0]["outputs"]["metrics"]["reason_codes"] == ["r"]
