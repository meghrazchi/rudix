"""Inline graph extraction paths moved to app/workers/ingestion/graph.py (R06-01)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.core.config import settings
from app.workers import document_tasks
from app.workers.ingestion.errors import DocumentPipelineTransientError


class _Graph:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def resolve_entity(self, **_: Any) -> Any:
        self.calls.append("resolve")
        return SimpleNamespace(
            canonical_entity_id=uuid4(),
            status="matched",
            candidate_score=0.9,
            canonical_name="Alpha Canonical",
        )

    def __getattr__(self, name: str) -> Any:
        async def _call(**_: Any) -> None:
            self.calls.append(name)

        return _call


def _entities(**_: Any) -> Any:
    entity = SimpleNamespace(
        entity_id=uuid4(),
        type="policy",
        name="Alpha",
        original_name="Alpha",
        aliases=[],
        language="en",
        confidence=0.9,
        evidence_span="Alpha",
        source_chunk_index=0,
    )
    return SimpleNamespace(
        entities=[entity], batch_count=1, total_chunks=1, validation_errors=0, llm_errors=0
    )


_LOGS: list[dict[str, Any]] = []
_STAGES: list[dict[str, Any]] = []


async def _run(
    monkeypatch: pytest.MonkeyPatch, *, strict: bool, extract: Any = None, relations: Any = None
) -> tuple[Any, list[str]]:
    statuses: list[str] = []
    _LOGS.clear()
    _STAGES.clear()
    monkeypatch.setattr(document_tasks, "log_document_event", lambda **kw: _LOGS.append(kw))
    graph = _Graph()

    async def _status(document_id: UUID, *, status: str, run_id: UUID | None = None) -> None:
        statuses.append(status)

    async def _extract(**kwargs: Any) -> Any:
        return _entities(**kwargs)

    async def _relations_fail(**_: Any) -> Any:
        raise RuntimeError("relation provider down")

    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "feature_enable_entity_extraction", True)
    monkeypatch.setattr(settings, "feature_enable_entity_resolution", True)
    monkeypatch.setattr(settings, "feature_enable_relation_extraction", True)
    monkeypatch.setattr(settings, "relation_extraction_strict_mode", strict)
    monkeypatch.setattr(document_tasks, "_update_document_graph_status_async", _status)
    monkeypatch.setattr(document_tasks, "_graph_service", graph)
    monkeypatch.setattr(
        document_tasks,
        "_entity_extraction_service",
        SimpleNamespace(extract_from_chunks=extract or _extract),
    )
    monkeypatch.setattr(
        document_tasks,
        "_relation_extraction_service",
        relations or SimpleNamespace(extract_from_chunks=_relations_fail),
    )

    class _Recorder:
        def __init__(self) -> None:
            self.events: list[tuple[str, str]] = []

        async def emit_stage(self, *, stage: str, stage_status: str, **kw: Any) -> None:
            self.events.append((stage, stage_status))
            _STAGES.append(kw)

    recorder = _Recorder()
    document = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        uploaded_by_user_id=uuid4(),
        filename="g.txt",
        language="en",
        graph_extraction_run_id=None,
    )
    result = await document_tasks._run_document_graph_extraction_async(
        document,
        request_id=None,
        organization_id=None,
        user_id=None,
        pipeline_type="document.process",
        chunk_pairs=[(0, "Alpha")],
        chunk_id_by_index={0: uuid4()},
        page_by_index={0: 1},
        pipeline_recorder=recorder,  # type: ignore[arg-type]
        clear_existing_facts=True,
    )
    return (result, recorder.events, graph.calls, statuses), statuses


async def test_relation_failure_is_recorded_in_lenient_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (result, events, calls, statuses), _ = await _run(monkeypatch, strict=False)
    assert result == {"entity_count": 1, "relation_count": 0}
    assert ("extract_relations", "failed") in events
    # R06-10: entity writes go through the batch method (one call per kind per document).
    assert "resolve" in calls and "upsert_entities_batch" in calls
    assert statuses[-1] == "completed"
    # R14-04: the failure carries the exception class, never its (provider) text.
    failed = [e for e in _LOGS if e.get("stage_status") == "failed"]
    assert [e["error_type"] for e in failed] == ["RuntimeError"]
    assert {"error_message": "RuntimeError"} in _STAGES
    assert "provider down" not in repr(_LOGS) + repr(_STAGES)


async def test_relation_failure_fails_the_run_in_strict_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(DocumentPipelineTransientError) as raised:
        await _run(monkeypatch, strict=True)
    assert raised.value.error_details["code"] == "RELATION_EXTRACTION_FAILED"
    assert "provider down" not in repr(raised.value.error_details) + str(raised.value)


async def test_graph_disabled_marks_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses: list[str] = []

    async def _status(document_id: UUID, *, status: str, run_id: UUID | None = None) -> None:
        statuses.append(status)

    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(document_tasks, "_update_document_graph_status_async", _status)
    document = SimpleNamespace(id=uuid4(), organization_id=uuid4(), uploaded_by_user_id=uuid4())
    result = await document_tasks._run_document_graph_extraction_async(
        document,
        request_id=None,
        organization_id=None,
        user_id=None,
        pipeline_type="document.process",
        chunk_pairs=[],
        chunk_id_by_index={},
        page_by_index={},
    )
    assert result == {"entity_count": 0, "relation_count": 0}
    assert statuses == ["skipped"]


async def test_a_combined_extraction_makes_no_second_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    resolved: list[dict[str, Any]] = []
    asked: list[bool] = []

    async def _extract(**kwargs: Any) -> Any:
        asked.append(kwargs["with_relations"])
        result = _entities()
        result.combined_relations = []
        return result

    def _resolve(batches: list[Any], **kwargs: Any) -> Any:
        resolved.append({"batches": batches, **kwargs})
        return SimpleNamespace(
            relations=[],
            batch_count=1,
            total_chunks=1,
            validation_errors=0,
            llm_errors=0,
            skipped_unknown_entity=0,
        )

    monkeypatch.setattr(settings, "graph_extraction_combined_enabled", True)
    (result, events, _calls, statuses), _ = await _run(
        monkeypatch,
        strict=True,
        extract=_extract,
        relations=SimpleNamespace(resolve_combined=_resolve),
    )
    assert asked == [True]
    assert result == {"entity_count": 1, "relation_count": 0}
    assert ("extract_relations", "completed") in events
    assert list(resolved[0]["entity_name_to_id"]) == ["alpha"]
    assert statuses[-1] == "completed"
