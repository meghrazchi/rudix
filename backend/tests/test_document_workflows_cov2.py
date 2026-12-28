"""Coverage round 2: document workflow guards, queue failures and bulk results (mocked ports)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.application.documents import workflows as wf
from app.domains.documents.schemas.documents import UploadDocumentMetadata
from app.models.enums import DocumentStatus

ORG = uuid4()
USER = uuid4()


def _session() -> Any:
    session = MagicMock()
    for name in ("commit", "rollback", "flush", "refresh", "execute", "add_all"):
        setattr(session, name, AsyncMock())
    return session


def _doc(status: str = "indexed", **kw: Any) -> Any:
    base: dict[str, Any] = {
        "id": uuid4(),
        "status": status,
        "retention_class": None,
        "deletion_hold_reason": None,
        "deletion_requested_at": None,
        "error_message": None,
        "organization_id": ORG,
    }
    base.update(kw)
    return SimpleNamespace(**base)


_UPDATED = object()


def _repo(updated: Any = _UPDATED) -> Any:
    repo = MagicMock()
    repo.update_document_status = AsyncMock(return_value=updated)
    repo.set_deletion_requested_at = AsyncMock()
    repo.get_document_by_id = AsyncMock()
    return repo


def _audit(wrote: bool = True) -> Any:
    audit = MagicMock()
    audit.record = AsyncMock(return_value=wrote)
    return audit


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = SimpleNamespace(
        stage=AsyncMock(return_value=uuid4()),
        publish=AsyncMock(return_value=SimpleNamespace(id="task-1")),
        outbox=SimpleNamespace(discard=AsyncMock(), publish_after_commit=AsyncMock()),
        result_or_raise=MagicMock(),
    )
    monkeypatch.setattr(wf, "task_outbox", fake)
    monkeypatch.setattr(wf, "create_document_version", AsyncMock())
    return fake


# ------------------------------------------------------------------ small helpers


@pytest.mark.asyncio
async def test_safe_commit_audit_only_paths() -> None:
    session = _session()
    await wf._safe_commit_audit_only(session, wrote_audit=False)
    session.commit.assert_not_awaited()
    await wf._safe_commit_audit_only(session, wrote_audit=True)
    session.commit.assert_awaited_once()
    session.commit.side_effect = RuntimeError("db gone")
    await wf._safe_commit_audit_only(session, wrote_audit=True)
    session.rollback.assert_awaited_once()


def test_safe_signature_name() -> None:
    assert wf._safe_signature_name(None) is None
    assert wf._safe_signature_name("   ") is None
    assert wf._safe_signature_name("Eicar  Test-File") == "Eicar Test-File"
    assert wf._safe_signature_name("<script>") is None
    assert len(wf._safe_signature_name("a" * 300) or "") == 120


@pytest.mark.asyncio
async def test_assign_collection_missing_and_duplicate_membership() -> None:
    session = _session()
    missing = MagicMock()
    missing.scalar_one_or_none = MagicMock(return_value=None)
    session.execute.return_value = missing
    ids = {"document_id": uuid4(), "collection_id": uuid4(), "organization_id": ORG}
    assert await wf._assign_collection(session, **ids) is False

    present = MagicMock()
    present.scalar_one_or_none = MagicMock(return_value=object())
    session.execute.return_value = present
    session.add = MagicMock()
    session.flush.side_effect = IntegrityError("stmt", {}, Exception("dup"))
    assert await wf._assign_collection(session, **ids) is True
    session.rollback.assert_awaited_once()


# ------------------------------------------------------------------ delete flows


@pytest.mark.asyncio
async def test_delete_workflow_missing_row_and_enqueue_failure(outbox: Any) -> None:
    kwargs: dict[str, Any] = {
        "request_id": "r",
        "actor_user_id": USER,
        "actor_organization_id": ORG,
        "audit_log_service": _audit(),
        "delete_document_task": object(),
    }
    session = _session()
    with pytest.raises(HTTPException) as gone:
        await wf.delete_document_workflow(
            document=_doc(), db_session=session, document_repository=_repo(None), **kwargs
        )
    assert gone.value.status_code == 404
    session.rollback.assert_awaited_once()

    outbox.publish.side_effect = RuntimeError("broker down")
    audit = _audit()
    kwargs["audit_log_service"] = audit
    with pytest.raises(HTTPException) as failed:
        await wf.delete_document_workflow(
            document=_doc(), db_session=_session(), document_repository=_repo(), **kwargs
        )
    assert failed.value.status_code == 503
    assert failed.value.detail == "Document marked for deletion but could not be queued"
    actions = [c.kwargs["action"] for c in audit.record.await_args_list]
    assert actions[-1] == "document.delete.enqueue_failed"


@pytest.mark.asyncio
async def test_retry_delete_failure_paths(outbox: Any) -> None:
    kwargs: dict[str, Any] = {
        "request_id": "r",
        "actor_user_id": USER,
        "actor_organization_id": ORG,
        "delete_document_task": object(),
    }
    with pytest.raises(HTTPException) as bad_status:
        await wf.retry_delete_document_workflow(
            document=_doc("indexed"),
            db_session=_session(),
            document_repository=_repo(),
            audit_log_service=_audit(),
            **kwargs,
        )
    assert bad_status.value.status_code == 409

    session = _session()
    with pytest.raises(HTTPException) as gone:
        await wf.retry_delete_document_workflow(
            document=_doc("failed"),
            db_session=session,
            document_repository=_repo(None),
            audit_log_service=_audit(),
            **kwargs,
        )
    assert gone.value.status_code == 404
    session.rollback.assert_awaited_once()

    outbox.publish.side_effect = RuntimeError("broker down")
    audit = _audit()
    with pytest.raises(HTTPException) as failed:
        await wf.retry_delete_document_workflow(
            document=_doc("failed"),
            db_session=_session(),
            document_repository=_repo(),
            audit_log_service=audit,
            **kwargs,
        )
    assert failed.value.detail == "Document marked for re-deletion but could not be queued"
    last = audit.record.await_args_list[-1].kwargs
    assert last["action"] == "document.delete.enqueue_failed"
    assert last["metadata"]["retry"] is True


@pytest.mark.asyncio
async def test_bulk_delete_reports_invalid_unknown_foreign_and_failed_documents(
    outbox: Any,
) -> None:
    mine_ok, mine_locked, foreign, unknown = _doc(), _doc(), _doc(organization_id=uuid4()), None
    lookup = {str(mine_ok.id): mine_ok, str(mine_locked.id): mine_locked, str(foreign.id): foreign}
    repo = _repo()

    async def get_document_by_id(session: Any, *, document_id: Any) -> Any:
        return lookup.get(str(document_id), unknown)

    repo.get_document_by_id = get_document_by_id
    mine_locked.status = DocumentStatus.deleted.value

    original = wf.delete_document_workflow

    async def fake_delete(*, document: Any, **kw: Any) -> Any:
        if document is mine_locked:
            raise HTTPException(status_code=409, detail="locked")
        return await original(document=document, **kw)

    wf_delete = wf.delete_document_workflow
    wf.delete_document_workflow = fake_delete  # type: ignore[assignment]
    try:
        result = await wf.bulk_delete_documents_workflow(
            request_id="r",
            actor_user_id=USER,
            actor_organization_id=ORG,
            document_ids=[
                "bad-id",
                str(uuid4()),
                str(foreign.id),
                str(mine_locked.id),
                str(mine_ok.id),
            ],
            db_session=_session(),
            document_repository=repo,
            audit_log_service=_audit(),
            delete_document_task=object(),
        )
    finally:
        wf.delete_document_workflow = wf_delete  # type: ignore[assignment]
    statuses = [(r.status, r.error) for r in result.results]
    assert statuses == [
        ("error", "Invalid document ID format"),
        ("not_found", None),
        ("not_found", None),
        ("error", "locked"),
        ("delete_requested", None),
    ]
    assert (result.accepted, result.retained, result.errors) == (1, 0, 4)


# ------------------------------------------------------------------ reindex


@pytest.mark.asyncio
async def test_reindex_rejects_blocked_states_and_missing_rows(outbox: Any) -> None:
    kwargs: dict[str, Any] = {
        "request_id": "r",
        "actor_user_id": USER,
        "actor_organization_id": ORG,
        "audit_log_service": _audit(),
        "reindex_document_task": object(),
    }
    expected = {
        "deleted": "Deleted documents cannot be re-indexed",
        "deleting": "Document is currently being deleted",
        "quarantined": "Quarantined documents cannot be re-indexed without admin review",
        "blocked": "Blocked documents cannot be re-indexed",
        "processing": "Document is already being processed",
    }
    for status_value, detail in expected.items():
        with pytest.raises(HTTPException) as info:
            await wf.reindex_document_workflow(
                document=_doc(status_value),
                db_session=_session(),
                document_repository=_repo(),
                **kwargs,
            )
        assert (info.value.status_code, info.value.detail) == (409, detail)

    session = _session()
    with pytest.raises(HTTPException) as gone:
        await wf.reindex_document_workflow(
            document=_doc("indexed"), db_session=session, document_repository=_repo(None), **kwargs
        )
    assert gone.value.status_code == 404
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_reindex_enqueue_failure_survives_restore_failure(outbox: Any) -> None:
    outbox.publish.side_effect = RuntimeError("broker down")
    repo = _repo()
    repo.update_document_status = AsyncMock(side_effect=[object(), RuntimeError("restore failed")])
    session = _session()
    with pytest.raises(HTTPException) as info:
        await wf.reindex_document_workflow(
            request_id="r",
            actor_user_id=USER,
            actor_organization_id=ORG,
            document=_doc("indexed", error_message="old"),
            db_session=session,
            document_repository=repo,
            audit_log_service=_audit(),
            reindex_document_task=object(),
            chunking_profile_config={"strategy": "token_recursive"},
        )
    assert info.value.detail == "Document re-index request could not be queued"
    session.rollback.assert_awaited_once()
    outbox.outbox.discard.assert_not_awaited()


# ------------------------------------------------------------------ upload


def _upload_file() -> Any:
    file = MagicMock()
    file.filename = "a.txt"
    file.content_type = "text/plain"
    file.read = AsyncMock(return_value=b"hello")
    file.close = AsyncMock()
    return file


def _patch_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        wf,
        "validate_upload",
        lambda **kw: SimpleNamespace(
            extension="txt",
            file_size_bytes=5,
            normalized_filename="a.txt",
            checksum_sha256="c" * 64,
            content_type="text/plain",
        ),
    )
    monkeypatch.setattr(
        wf,
        "check_for_duplicate",
        AsyncMock(
            return_value=SimpleNamespace(is_duplicate=False, action=None, existing_document_id=None)
        ),
    )
    monkeypatch.setattr(wf.object_storage, "put_object", AsyncMock())


def _upload_args(object_storage_client: Any, repo: Any, metadata: Any = None) -> dict[str, Any]:
    plan = MagicMock()
    plan.ensure_within_limit = AsyncMock()
    plan.record_usage = AsyncMock()
    scanner = MagicMock()
    scanner.scan_bytes = AsyncMock(
        return_value=SimpleNamespace(
            status="clean", scanner="clamav", signature=None, duration_ms=1, error_type=None
        )
    )
    return {
        "request_id": "r",
        "file": _upload_file(),
        "organization_id": ORG,
        "user_id": USER,
        "db_session": _session(),
        "document_repository": repo,
        "audit_log_service": _audit(),
        "malware_scan_service": scanner,
        "plan_enforcement_service": plan,
        "process_document_task": object(),
        "object_storage_client": object_storage_client,
        "upload_metadata": metadata,
    }


@pytest.mark.asyncio
async def test_upload_requires_object_storage(monkeypatch: pytest.MonkeyPatch, outbox: Any) -> None:
    _patch_upload(monkeypatch)
    with pytest.raises(HTTPException) as info:
        await wf.upload_document_workflow(**_upload_args(None, MagicMock()))
    assert (info.value.status_code, info.value.detail) == (503, "Object storage is unavailable")


@pytest.mark.asyncio
async def test_upload_cleans_up_storage_even_when_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch, outbox: Any
) -> None:
    _patch_upload(monkeypatch)
    delete = AsyncMock(side_effect=RuntimeError("storage down"))
    monkeypatch.setattr(wf.object_storage, "delete_object", delete)
    repo = MagicMock()
    repo.create_document = AsyncMock(side_effect=RuntimeError("db write failed"))
    client = SimpleNamespace(delete_object=lambda **kw: None)
    args = _upload_args(client, repo)
    with pytest.raises(HTTPException) as info:
        await wf.upload_document_workflow(**args)
    assert (info.value.status_code, info.value.detail) == (
        500,
        "Failed to persist document metadata",
    )
    delete.assert_awaited_once()
    args["db_session"].rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_upload_ignores_unparseable_collection_id(
    monkeypatch: pytest.MonkeyPatch, outbox: Any
) -> None:
    _patch_upload(monkeypatch)
    document = SimpleNamespace(id=uuid4(), filename="a.txt")
    repo = MagicMock()
    repo.create_document = AsyncMock(return_value=document)
    outbox.result_or_raise.return_value = SimpleNamespace(id="t1")
    args = _upload_args(
        object(), repo, UploadDocumentMetadata(collection_id="not-a-uuid", tags=["a", "b"])
    )
    response = await wf.upload_document_workflow(**args)
    assert response.collection_assigned is False and response.queue_status == "queued"
    assert repo.create_document.await_args.kwargs["tags"] == "a,b"
