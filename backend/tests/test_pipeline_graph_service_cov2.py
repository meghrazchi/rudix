"""Pure-function tests for pipeline graph aggregation helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.domains.pipeline.services import pipeline_graph_service as svc

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _event(node: str, sequence: int, **fields: Any) -> Any:
    base: dict[str, Any] = {
        "node_name": node,
        "sequence": sequence,
        "status": "completed",
        "started_at": None,
        "completed_at": None,
        "duration_ms": None,
        "inputs_json": None,
        "outputs_json": None,
        "config_json": None,
        "logs_json": None,
        "error_message": None,
        "error_details_json": None,
    }
    base.update(fields)
    return SimpleNamespace(**base)


@pytest.mark.parametrize(
    ("raw", "canonical", "section"),
    [
        ("document.process", "document.process", "ingestion"),
        ("document.reindex", "document.process", "ingestion"),
        ("document.delete", "document.process", "ingestion"),
        ("chat.query", "chat.answer", "query"),
        ("evaluation.run", "evaluation.run", "evaluation"),
        ("something.else", "something.else", "query"),
    ],
)
def test_canonical_type_and_section(raw: str, canonical: str, section: str) -> None:
    assert svc.canonical_pipeline_type(raw) == canonical
    assert svc.pipeline_section_for_type(raw) == section


def test_node_label_description_and_status_mapping() -> None:
    assert svc.pipeline_node_label("validate_citations") == "Validate citations"
    assert svc.pipeline_node_label("my-custom_node.step") == "My Custom Node Step"
    assert svc.pipeline_node_label(" . ") == "Node"
    assert svc.pipeline_node_description("llm") == "Generate answer from grounded prompt."
    assert "Node-specific execution data" in svc.pipeline_node_description("unknown")
    assert svc.pipeline_event_status_to_node_status("started") == "running"
    for status in ("completed", "failed", "skipped"):
        assert svc.pipeline_event_status_to_node_status(status) == status
    assert svc.pipeline_event_status_to_node_status("weird") == "pending"


def test_object_and_log_helpers_and_metrics() -> None:
    assert svc._as_object({1: "a"}) == {"1": "a"}
    assert svc._as_object(["x"]) == {}
    assert svc._as_log_lines([1, "two"]) == ["1", "two"]
    assert svc._as_log_lines("nope") == []
    with_metrics = _event("n", 1, outputs_json={"metrics": {2: "x"}})
    assert svc._node_metrics(with_metrics) == {"2": "x"}
    assert svc._node_metrics(_event("n", 1, outputs_json={"metrics": "bad"})) == {}
    assert svc._node_metrics(_event("n", 1)) == {}


def test_aggregate_nodes_orders_by_first_sequence_and_merges_events() -> None:
    events = [
        _event("extract", 1, status="started", started_at=T0),
        _event("chunk", 2, status="completed", duration_ms=40, outputs_json={"metrics": {"k": 1}}),
        _event(
            "extract",
            3,
            status="completed",
            started_at=T0 + timedelta(seconds=1),
            completed_at=T0 + timedelta(seconds=3),
        ),
        _event("late", 4, status="failed", started_at=T0, completed_at=T0 - timedelta(seconds=5)),
        _event("odd", 5, status="queued"),
    ]
    nodes = svc.aggregate_pipeline_nodes(pipeline_type="document.reindex", events=events)
    assert [n.node_id for n in nodes] == ["extract", "chunk", "late", "odd"]

    extract = nodes[0]
    assert extract.section == "ingestion" and extract.label == "Extract"
    assert extract.status == "completed"
    assert extract.started_at == T0
    assert extract.completed_at == T0 + timedelta(seconds=3)
    assert extract.duration_ms == 3000

    chunk = nodes[1]
    assert chunk.duration_ms == 40 and chunk.metrics == {"k": 1}
    assert chunk.started_at is None and chunk.completed_at is None

    assert nodes[2].duration_ms == 0  # negative spans clamp to zero
    assert nodes[2].status == "failed"
    assert nodes[3].status == "pending" and nodes[3].duration_ms is None
    assert svc.aggregate_pipeline_nodes(pipeline_type="chat.query", events=[]) == []


def test_build_edges() -> None:
    assert svc.build_pipeline_edges([]) == []
    assert svc.build_pipeline_edges(["a"]) == []
    assert svc.build_pipeline_edges(["a", "b", "c"]) == [
        {"id": "a->b:0", "source": "a", "target": "b"},
        {"id": "b->c:1", "source": "b", "target": "c"},
    ]


def test_node_detail_uses_first_non_empty_inputs_and_latest_event() -> None:
    events = [
        _event("embed", 1, status="started", inputs_json={}, started_at=T0),
        _event("embed", 2, status="started", inputs_json={"n": 3}),
        _event(
            "embed",
            3,
            status="failed",
            started_at=T0,
            completed_at=T0 + timedelta(milliseconds=1500),
            outputs_json={"metrics": {"tokens": 9}, "x": 1},
            config_json={"model": "m"},
            logs_json=["a", 2],
            error_message="boom",
            error_details_json={"code": 7},
        ),
    ]
    detail = svc.build_pipeline_node_detail(events=events)
    assert detail["node_id"] == "embed" and detail["title"] == "Embed"
    assert detail["status"] == "failed"
    assert detail["inputs"] == {"n": 3}
    assert detail["outputs"] == {"metrics": {"tokens": 9}, "x": 1}
    assert detail["config"] == {"model": "m"}
    assert detail["logs"] == ["a", "2"]
    assert detail["error_message"] == "boom" and detail["error_details"] == {"code": 7}
    assert detail["metrics"] == {"tokens": 9}
    assert detail["duration_ms"] == 1500

    empty = svc.build_pipeline_node_detail(events=[_event("llm", 1, status="started")])
    assert empty["inputs"] == {} and empty["duration_ms"] is None
    assert empty["status"] == "running" and empty["logs"] == []
