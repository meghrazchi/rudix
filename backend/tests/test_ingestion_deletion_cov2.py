"""Failure and degradation paths of ``documents.delete`` (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.workers import document_tasks
from app.workers.base_task import TransientTaskError
from app.workers.ingestion import deletion
from app.workers.ingestion.errors import (
    DocumentPipelinePermanentError,
    DocumentPipelineTransientError,
)


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeRecorder:
    def __init__(self) -> None:
        self.stages: list[tuple[str, str]] = []
        self.failed: list[str] = []
        self.finalized: list[str] = []

    async def emit_stage(self, *, stage: str, stage_status: str, **_: Any) -> None:
        self.stages.append((stage, stage_status))

    async def fail_stage_if_open(self, *, stage: str, **_: Any) -> None:
        self.failed.append(stage)

    async def finalize_run(self, *, status: str, **_: Any) -> None:
        self.finalized.append(status)


class Env:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.session = FakeSession()
        self.recorder = FakeRecorder()
        self.events: list[dict[str, Any]] = []
        self.document: Any = SimpleNamespace(
            id=uuid4(),
            organization_id=uuid4(),
            uploaded_by_user_id=uuid4(),
            filename="f.pdf",
            file_type="pdf",
            storage_bucket="bucket",
            storage_object_key="orgs/o/docs/d/file.pdf",
        )
        self.update_result: Any = SimpleNamespace(id=self.document.id)
        self.metadata_error: Exception | None = None
        self.graph_error: Exception | None = None
        self.graph_result: Any = None
        self.qdrant_error: Exception | None = None
        self.storage_error: Exception | None = None
        env = self

        class Repo:
            async def get_document_by_id(self, session: Any, **_: Any) -> Any:
                return env.document

            async def delete_document_chunks(self, session: Any, **_: Any) -> int:
                if env.metadata_error is not None:
                    raise env.metadata_error
                return 3

            async def delete_document_pages(self, session: Any, **_: Any) -> int:
                return 2

            async def update_document_status(self, session: Any, **_: Any) -> Any:
                return env.update_result

        class Qdrant:
            async def delete_document_points(self, **_: Any) -> None:
                if env.qdrant_error is not None:
                    raise env.qdrant_error

        class Graph:
            async def clear_document_graph_facts(self, **_: Any) -> Any:
                if env.graph_error is not None:
                    raise env.graph_error
                return env.graph_result

        @asynccontextmanager
        async def session_local() -> Any:
            yield env.session

        class Recorder:
            @staticmethod
            async def create(**_: Any) -> FakeRecorder:
                return env.recorder

        async def noop(*args: Any, **kwargs: Any) -> None:
            return None

        def delete_objects(*, bucket: str, prefix: str) -> int:
            if env.storage_error is not None:
                raise env.storage_error
            return 4

        monkeypatch.setattr(document_tasks, "SessionLocal", session_local)
        monkeypatch.setattr(document_tasks, "_document_repository", Repo())
        monkeypatch.setattr(document_tasks, "_qdrant_service", Qdrant())
        monkeypatch.setattr(document_tasks, "_graph_service", Graph())
        monkeypatch.setattr(
            document_tasks, "log_document_event", lambda **kw: self.events.append(kw)
        )
        monkeypatch.setattr(deletion, "PipelineRunRecorder", Recorder)
        monkeypatch.setattr(deletion, "delete_document_evaluation_points", noop)
        monkeypatch.setattr(deletion, "delete_stage_state", noop)
        monkeypatch.setattr(deletion, "forget_document", noop)
        monkeypatch.setattr(deletion, "_delete_objects_by_prefix", delete_objects)

    async def run(self, document_id: str | UUID | None = None) -> tuple[int, int]:
        return await deletion._delete_document_assets_async(
            str(document_id or self.document.id), request_id="req"
        )


def failure_code(error: BaseException) -> str:
    return str(error.error_details["code"])  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_delete_succeeds_and_reports_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(monkeypatch)
    assert await env.run() == (3, 2)
    assert env.session.commits == 1 and env.session.rollbacks == 0
    assert env.recorder.finalized == ["completed"]
    assert ("delete_metadata", "completed") in env.recorder.stages


@pytest.mark.asyncio
async def test_invalid_or_unknown_document_is_a_permanent_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(monkeypatch)
    with pytest.raises(DocumentPipelinePermanentError) as invalid:
        await env.run("not-a-uuid")
    assert failure_code(invalid.value) == "INVALID_DOCUMENT_ID"
    env.document = None
    with pytest.raises(DocumentPipelinePermanentError) as missing:
        await env.run(uuid4())
    assert failure_code(missing.value) == "DOCUMENT_NOT_FOUND"


@pytest.mark.asyncio
async def test_index_delete_failures_are_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(monkeypatch)
    env.qdrant_error = ValueError("bad filter")
    with pytest.raises(DocumentPipelinePermanentError) as invalid:
        await env.run()
    assert failure_code(invalid.value) == "QDRANT_DELETE_FILTER_INVALID"
    assert env.recorder.failed == ["delete_index"] and env.recorder.finalized == ["failed"]
    env.qdrant_error = RuntimeError("qdrant down")
    with pytest.raises(DocumentPipelineTransientError) as down:
        await env.run()
    assert failure_code(down.value) == "QDRANT_DELETE_FAILED"


@pytest.mark.asyncio
async def test_storage_failures_are_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(monkeypatch)
    env.document.storage_object_key = ""
    with pytest.raises(DocumentPipelinePermanentError) as empty:
        await env.run()
    assert failure_code(empty.value) == "SOURCE_OBJECT_KEY_INVALID"
    env.document.storage_object_key = "orgs/o/docs/d/file.pdf"
    env.storage_error = TransientTaskError("storage down")
    with pytest.raises(DocumentPipelineTransientError) as down:
        await env.run()
    assert failure_code(down.value) == "SOURCE_OBJECT_DELETE_FAILED"


@pytest.mark.asyncio
async def test_graph_cleanup_failure_does_not_block_the_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(monkeypatch)
    env.graph_error = RuntimeError("neo4j down")
    assert await env.run() == (3, 2)
    failed = [e for e in env.events if e.get("stage") == "delete_graph"]
    assert failed and failed[0]["stage_status"] == "failed"
    assert failed[0]["error_type"] == "RuntimeError"
    assert "neo4j down" not in str(failed)


@pytest.mark.asyncio
async def test_related_documents_are_resynced_before_the_metadata_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(monkeypatch)
    related = uuid4()
    env.graph_result = {"related_document_ids": [str(related)]}
    seen: list[tuple[list[UUID], int]] = []

    async def resync(deps: Any, ids: list[UUID], *, organization_id: str) -> int:
        seen.append((ids, env.session.commits))
        return len(ids)

    monkeypatch.setattr(deletion, "resync_related_documents", resync)
    assert await env.run() == (3, 2)
    # Queued before the metadata transaction, so a failed commit cannot lose the ids.
    assert seen == [([related], 0)]
    assert env.session.commits == 1


@pytest.mark.asyncio
async def test_related_documents_are_resynced_even_when_the_metadata_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(monkeypatch)
    related = uuid4()
    env.graph_result = {"related_document_ids": [str(related)]}
    env.update_result = None
    seen: list[list[UUID]] = []

    async def resync(deps: Any, ids: list[UUID], *, organization_id: str) -> int:
        seen.append(ids)
        return len(ids)

    monkeypatch.setattr(deletion, "resync_related_documents", resync)
    with pytest.raises(DocumentPipelineTransientError):
        await env.run()
    assert seen == [[related]]
    assert env.session.rollbacks == 1 and env.session.commits == 0


@pytest.mark.asyncio
async def test_metadata_failures_roll_back_and_are_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = Env(monkeypatch)
    env.update_result = None
    with pytest.raises(DocumentPipelineTransientError) as lost:
        await env.run()
    assert failure_code(lost.value) == "STATUS_DELETED_UPDATE_FAILED"
    assert env.session.rollbacks == 1 and env.session.commits == 0
    assert env.recorder.failed == ["delete_metadata"]

    env.update_result = SimpleNamespace(id=env.document.id)
    env.metadata_error = RuntimeError("deadlock")
    with pytest.raises(RuntimeError, match="deadlock"):
        await env.run()
    assert env.session.rollbacks == 2
    # A plain error carries no stage: the stage that was running is recorded.
    assert env.recorder.failed[-1] == "delete_metadata"
    assert env.recorder.finalized[-1] == "failed"
