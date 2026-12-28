import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.schemas.troubleshooting_bundle import (
    BundleRedactionConfig,
    BundleSourceType,
)
from app.domains.admin.services.troubleshooting_bundle_service import (
    AccessDeniedError,
    NotFoundError,
    TroubleshootingBundleService,
    _build_lifecycle_from_events,
    _build_log_entries,
    _extract_citations_from_trust_metadata,
    _extract_config_fingerprint_from_trust_metadata,
    _extract_retrieval_from_trust_metadata,
    _redact_str,
    _safe_float,
    _safe_str,
)
from app.models.chat import ChatMessage, ChatSession
from app.models.connector_sync import ConnectorSyncRun, SyncConflict
from app.models.document import Document
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationSet
from app.models.failed_job import FailedJob
from app.models.pipeline import PipelineEvent, PipelineRun

ORG = uuid4()
OTHER_ORG = uuid4()
ACTOR = uuid4()


async def _build(session: AsyncSession, source_type, source_id, org=ORG, **cfg):
    return await TroubleshootingBundleService().build(
        session,
        source_type=source_type,
        source_id=source_id,
        organization_id=org,
        actor_user_id=ACTOR,
        config=BundleRedactionConfig(**cfg),
        include_markdown=True,
    )


def test_small_helpers() -> None:
    assert _redact_str(None) is None
    assert _redact_str("secret") == "<redacted>"
    assert _redact_str("   ") == "   "
    assert _safe_str(None) is None
    assert _safe_str(3) == "3"
    assert _safe_float(None) is None
    assert _safe_float("1.5") == 1.5
    assert _safe_float("abc") is None


def test_lifecycle_latency_prefers_timestamps_then_duration() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    e2 = PipelineEvent(
        sequence=2, node_name="embed", status="completed", duration_ms=42, error_message="boom"
    )
    e1 = PipelineEvent(
        sequence=1,
        node_name="extract",
        status="completed",
        started_at=t0,
        completed_at=t0 + timedelta(seconds=2),
    )
    stages = _build_lifecycle_from_events([e2, e1])
    assert [s.stage for s in stages] == ["extract", "embed"]
    assert stages[0].latency_ms == 2000
    assert stages[1].latency_ms == 42
    assert stages[1].error_message == "<redacted>"
    assert stages[0].error_message is None


def test_log_entries_redaction_flags() -> None:
    raw = [
        "not-a-dict",
        {
            "event": "retrieve",
            "level": "warning",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "snippet": "private text",
            "chunk_text": "private chunk",
            "prompt": "private prompt",
            "system_prompt": "sys",
            "count": 3,
        },
        {"event": "bad-ts", "timestamp": "nope"},
    ]
    entries = _build_log_entries(raw, BundleRedactionConfig())
    assert len(entries) == 2
    assert entries[0].level == "warning"
    assert entries[0].timestamp is not None
    assert entries[0].fields.get("count") == 3
    for key in ("snippet", "chunk_text", "prompt", "system_prompt"):
        assert key not in entries[0].fields
    assert entries[1].timestamp is None and entries[1].level == "info"

    keep = _build_log_entries(
        raw, BundleRedactionConfig(redact_snippets=False, redact_prompts=False)
    )
    assert "snippet" in keep[0].fields and "prompt" in keep[0].fields
    assert _build_log_entries(raw, BundleRedactionConfig(include_redacted_logs=False)) == []


def test_trust_metadata_extractors() -> None:
    assert _extract_retrieval_from_trust_metadata(None) is None
    assert _extract_retrieval_from_trust_metadata({"x": 1}) is None
    rd = _extract_retrieval_from_trust_metadata(
        {"retrieval_diagnostics": {"rag_profile_key": "p", "top_k": 5, "scores": [{"a": 1}]}}
    )
    assert rd is not None and rd.profile_key == "p" and rd.top_k == 5
    assert _extract_config_fingerprint_from_trust_metadata({}) is None
    assert _extract_config_fingerprint_from_trust_metadata(None) is None
    fp = _extract_config_fingerprint_from_trust_metadata(
        {"rag_profile_key": "k", "collection_ids": [1, 2], "active_feature_flags": ["f"]}
    )
    assert fp is not None and fp.collection_ids == ["1", "2"] and fp.feature_flags == ["f"]

    assert _extract_citations_from_trust_metadata(None, BundleRedactionConfig()) == []
    cites = {
        "citations": [
            "bad",
            {
                "document_id": "d1",
                "document_filename": "a.pdf",
                "retrieval_score": "0.4",
                "page_number": 2,
            },
        ]
    }
    hidden = _extract_citations_from_trust_metadata(cites, BundleRedactionConfig())
    assert len(hidden) == 1 and hidden[0].document_filename is None
    assert hidden[0].citation_index == 1 and hidden[0].retrieval_score == 0.4
    shown = _extract_citations_from_trust_metadata(
        cites, BundleRedactionConfig(redact_source_content=False)
    )
    assert shown[0].document_filename == "a.pdf"


async def _seed_chat(db: AsyncSession, org=ORG, confidence=0.3, trust=None):
    chat = ChatSession(organization_id=org, user_id=ACTOR)
    db.add(chat)
    await db.flush()
    msg = ChatMessage(
        chat_session_id=chat.id,
        role="assistant",
        content="secret answer",
        confidence_score=confidence,
        model_name="gpt-x",
        token_input_count=10,
        token_output_count=5,
        latency_ms=120,
        trust_metadata_json=trust
        if trust is not None
        else {
            "trace_id": "tr-1",
            "request_id": "rq-1",
            "scope_mode": "all",
            "policy_enforcement": {"action": "refuse"},
            "rag_profile_key": "default",
            "retrieval_diagnostics": {"retrieval_strategy": "hybrid", "top_k": 4},
            "citations": [{"document_id": "d", "trust_status": "trusted"}],
        },
    )
    db.add(msg)
    await db.flush()
    run = PipelineRun(
        organization_id=org,
        pipeline_type="chat.query",
        status="completed",
        chat_message_id=msg.id,
        logs_json=[{"event": "step", "prompt": "p", "k": "v"}],
    )
    db.add(run)
    await db.flush()
    db.add(
        PipelineEvent(pipeline_run_id=run.id, sequence=1, node_name="retrieve", status="completed")
    )
    await db.commit()
    return msg


@pytest.mark.asyncio
async def test_chat_bundle_contents_and_markdown(db_session: AsyncSession) -> None:
    msg = await _seed_chat(db_session)
    bundle = await _build(db_session, BundleSourceType.chat_message, msg.id)
    assert bundle.identifiers.trace_id == "tr-1"
    assert bundle.identifiers.request_id == "rq-1"
    d = bundle.detail
    assert d.policy_enforced is True and d.policy_action == "refuse"
    assert d.model.model_name == "gpt-x" and d.model.token_input_count == 10
    assert d.retrieval is not None and d.retrieval.strategy == "hybrid"
    assert [w.code for w in bundle.warnings] == ["LOW_CONFIDENCE"]
    assert [s.stage for s in bundle.lifecycle_stages] == ["retrieve"]
    assert bundle.logs[0].fields == {"k": "v"}
    md = bundle.markdown_summary or ""
    assert "**Trace ID:** `tr-1`" in md and "LOW_CONFIDENCE" in md
    assert "| retrieve | completed |" in md and "RAG Profile:** `default`" in md
    assert "secret answer" not in bundle.model_dump_json()


@pytest.mark.asyncio
async def test_chat_bundle_without_trust_metadata_and_high_confidence(
    db_session: AsyncSession,
) -> None:
    msg = await _seed_chat(db_session, confidence=0.9, trust={})
    bundle = await _build(db_session, BundleSourceType.chat_message, msg.id)
    assert bundle.warnings == []
    assert bundle.detail.retrieval is None and bundle.detail.policy_enforced is False


@pytest.mark.asyncio
async def test_chat_bundle_not_found_and_cross_org(db_session: AsyncSession) -> None:
    msg = await _seed_chat(db_session)
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.chat_message, uuid4())
    with pytest.raises(AccessDeniedError):
        await _build(db_session, BundleSourceType.chat_message, msg.id, org=OTHER_ORG)


@pytest.mark.asyncio
async def test_document_bundle_warnings_and_isolation(db_session: AsyncSession) -> None:
    doc = Document(
        organization_id=ORG,
        filename="secret-name.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key="k",
        status="failed",
        ocr_quality_status="low",
        extraction_snapshot={"word_count": 99, "strategy": "ocr"},
    )
    db_session.add(doc)
    await db_session.flush()
    run = PipelineRun(
        organization_id=ORG,
        pipeline_type="document.process",
        status="failed",
        document_id=doc.id,
        logs_json=[{"event": "extract", "level": "error"}],
    )
    db_session.add(run)
    await db_session.flush()
    db_session.add(
        PipelineEvent(
            pipeline_run_id=run.id,
            sequence=1,
            node_name="extract",
            status="failed",
            error_message="stack",
        )
    )
    await db_session.commit()

    bundle = await _build(db_session, BundleSourceType.document, doc.id)
    assert bundle.detail.filename is None
    assert bundle.detail.word_count == 99 and bundle.detail.extraction_strategy == "ocr"
    assert {w.code for w in bundle.warnings} == {"LOW_OCR_QUALITY", "DOCUMENT_FAILED"}
    assert bundle.lifecycle_stages[0].error_message == "<redacted>"
    assert bundle.logs[0].event == "extract"
    shown = await _build(db_session, BundleSourceType.document, doc.id, redact_source_content=False)
    assert shown.detail.filename == "secret-name.pdf"
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.document, doc.id, org=OTHER_ORG)


@pytest.mark.asyncio
async def test_failed_job_bundle(db_session: AsyncSession) -> None:
    job = FailedJob(
        organization_id=ORG,
        task_id="t1",
        task_name="app.tasks.x",
        job_type="document.process",
        status="failed",
        attempt_count=5,
        is_retryable=False,
        error_code="E1",
    )
    db_session.add(job)
    await db_session.commit()
    bundle = await _build(db_session, BundleSourceType.failed_job, job.id)
    assert {w.code for w in bundle.warnings} == {"NOT_RETRYABLE", "HIGH_ATTEMPT_COUNT"}
    assert bundle.lifecycle_stages[0].error_code == "E1"
    assert bundle.detail.attempt_count == 5
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.failed_job, job.id, org=OTHER_ORG)


async def _seed_eval(db: AsyncSession, status: str, passes: list[bool]):
    # runs are organisation-scoped through their evaluation set
    eval_set = EvaluationSet(organization_id=ORG, name=f"set-{uuid4().hex[:6]}")
    db.add(eval_set)
    await db.flush()
    run = EvaluationRun(evaluation_set_id=eval_set.id, status=status, model_profile_key="m")
    db.add(run)
    await db.flush()
    for i, ok in enumerate(passes):
        db.add(
            EvaluationResult(
                evaluation_run_id=run.id,
                evaluation_question_id=uuid4(),
                retrieval_score=0.5 + i / 10,
                faithfulness_score=0.8,
                latency_ms=100 * (i + 1),
                details={"passed": ok},
            )
        )
    await db.commit()
    return run


@pytest.mark.asyncio
async def test_evaluation_run_bundle_aggregates(db_session: AsyncSession) -> None:
    run = await _seed_eval(db_session, "failed", [True, False, False])
    bundle = await _build(db_session, BundleSourceType.evaluation_run, run.id)
    d = bundle.detail
    assert d.total_questions == 3 and d.failed_count == 2
    assert d.avg_latency_ms == 200
    assert d.avg_faithfulness_score == pytest.approx(0.8)
    assert {w.code for w in bundle.warnings} == {"EVAL_RUN_FAILED", "HIGH_FAILURE_RATE"}
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.evaluation_run, uuid4())


@pytest.mark.asyncio
async def test_evaluation_run_without_results(db_session: AsyncSession) -> None:
    run = await _seed_eval(db_session, "completed", [])
    bundle = await _build(db_session, BundleSourceType.evaluation_run, run.id)
    assert bundle.detail.total_questions == 0 and bundle.warnings == []
    assert bundle.detail.avg_retrieval_score is None


@pytest.mark.asyncio
async def test_connector_sync_bundle_failed_and_isolation(db_session: AsyncSession) -> None:
    row = ConnectorSyncRun(
        organization_id=ORG,
        sync_job_id=uuid4(),
        connection_id=uuid4(),
        status="failed",
        sync_version=1,
        error_message="token abc leaked",
        error_details_json={"code": "AUTH"},
        celery_task_id="cel-1",
    )
    db_session.add(row)
    await db_session.commit()
    bundle = await _build(db_session, BundleSourceType.connector_sync, row.id)
    assert bundle.identifiers.celery_task_id == "cel-1"
    assert bundle.detail.error_code == "AUTH"
    assert bundle.detail.error_message_redacted is True
    assert [w.code for w in bundle.warnings] == ["SYNC_FAILED"]
    assert bundle.lifecycle_stages[0].error_message == "<redacted>"
    assert "token abc leaked" not in bundle.model_dump_json()
    assert "**Celery Task:** `cel-1`" in (bundle.markdown_summary or "")
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.connector_sync, row.id, org=OTHER_ORG)


@pytest.mark.asyncio
async def test_connector_sync_bundle_not_found_and_cross_org(db_session: AsyncSession) -> None:
    row = ConnectorSyncRun(
        organization_id=ORG,
        sync_job_id=uuid4(),
        connection_id=uuid4(),
        status="completed",
        sync_version=1,
    )
    db_session.add(row)
    await db_session.commit()
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.connector_sync, row.id, org=OTHER_ORG)
    with pytest.raises(NotFoundError):
        await _build(db_session, BundleSourceType.connector_sync, uuid4())


@pytest.mark.asyncio
async def test_unknown_source_type_rejected(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError):
        await _build(db_session, "nope", uuid4())


@pytest.mark.asyncio
async def test_evaluation_run_bundle_is_organization_scoped(db_session: AsyncSession) -> None:
    run = await _seed_eval(db_session, "completed", [True])
    with pytest.raises((NotFoundError, AccessDeniedError)):
        await _build(db_session, BundleSourceType.evaluation_run, run.id, org=OTHER_ORG)
    # the owning organisation still gets its bundle
    own = await _build(db_session, BundleSourceType.evaluation_run, run.id)
    assert own.detail.total_questions == 1


@pytest.mark.asyncio
async def test_evaluation_run_cross_org_is_indistinguishable_from_missing(
    db_session: AsyncSession,
) -> None:
    """Security regression: a foreign run raises the same error as an unknown id."""
    run = await _seed_eval(db_session, "failed", [False])
    with pytest.raises(NotFoundError) as foreign:
        await _build(db_session, BundleSourceType.evaluation_run, run.id, org=OTHER_ORG)
    with pytest.raises(NotFoundError) as missing:
        await _build(db_session, BundleSourceType.evaluation_run, uuid4(), org=OTHER_ORG)
    assert type(foreign.value) is type(missing.value)
    assert "failed" not in str(foreign.value)


@pytest.mark.asyncio
async def test_connector_sync_bundle_counts_conflicts(db_session: AsyncSession) -> None:
    row = ConnectorSyncRun(
        organization_id=ORG,
        sync_job_id=uuid4(),
        connection_id=uuid4(),
        status="completed",
        sync_version=1,
    )
    db_session.add(row)
    await db_session.flush()
    for _ in range(2):
        db_session.add(
            SyncConflict(
                organization_id=ORG,
                connection_id=row.connection_id,
                sync_run_id=row.id,
                provider_item_id=f"item-{uuid4().hex[:6]}",
                conflict_type="renamed",
                status="open",
            )
        )
    await db_session.commit()
    bundle = await _build(db_session, BundleSourceType.connector_sync, row.id)
    assert bundle.detail.conflict_count == 2
