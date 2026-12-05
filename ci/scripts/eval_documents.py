"""Documents of the CI evaluation datasets: find, upload, and wait for indexing.

Used by ``ci/scripts/eval_bootstrap.py``. A dataset document is matched by its filename and
its content hash tag (``ci-eval-sha256:<hash>``); never prints document text.
"""

from __future__ import annotations

import time
import urllib.parse
import uuid
from typing import Any

from eval_api import PAGE_LIMIT, Api, ApiError, BootstrapError, _fail, _info
from eval_dataset import DatasetDocument

DOCUMENT_TAG = "ci-eval"
HASH_TAG_PREFIX = "ci-eval-sha256:"
READY_STATUSES = frozenset({"indexed"})
GONE_STATUSES = frozenset({"delete_requested", "deleting", "deleted", "retained_by_policy"})
FAILED_STATUSES = frozenset(
    {"failed", "quarantined", "blocked", "infected", "extraction_failed", "unsupported", "skipped"}
)


def _hash_tag(document: DatasetDocument) -> str:
    return f"{HASH_TAG_PREFIX}{document.sha256[:32]}"


def _multipart(document: DatasetDocument) -> tuple[bytes, str]:
    boundary = f"rudix-ci-{uuid.uuid4().hex}"
    content_types = {".txt": "text/plain", ".pdf": "application/pdf"}
    file_type = content_types.get(
        document.path.suffix.lower(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    parts = [
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{document.filename}"\r\nContent-Type: {file_type}\r\n\r\n'
        ).encode()
        + document.content
        + b"\r\n"
    ]
    for name, value in (
        ("tags", f"{DOCUMENT_TAG},{_hash_tag(document)}"),
        ("source", "ci/eval"),
    ):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode()
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _find_document(api: Api, document: DatasetDocument) -> dict[str, Any] | None:
    query = urllib.parse.urlencode({"search": document.filename, "limit": PAGE_LIMIT})
    try:
        listing = api.call("GET", f"/documents?{query}")
    except ApiError as exc:
        raise _fail(f"Listing documents for {document.filename}", exc) from None
    tag = _hash_tag(document)
    matches: list[dict[str, Any]] = [
        item
        for item in listing.get("items") or []
        if item.get("filename") == document.filename
        and tag in (item.get("tags") or [])
        and item.get("status") not in GONE_STATUSES
    ]
    ready = [item for item in matches if item.get("status") in READY_STATUSES]
    pending = [item for item in matches if item.get("status") not in FAILED_STATUSES]
    if ready or pending:
        return (ready or pending)[0]
    if matches:
        failed = matches[0]
        raise BootstrapError(
            f"Document {document.filename} ({failed.get('document_id')}) has status "
            f"{failed.get('status')}. Delete it in the UI so the next run uploads it again."
        )
    return None


def _upload(api: Api, document: DatasetDocument) -> str:
    data, content_type = _multipart(document)
    try:
        response = api.call("POST", "/documents/upload", data=data, content_type=content_type)
    except ApiError as exc:
        if exc.status == 403:
            raise BootstrapError(
                f"Uploading {document.filename} was refused (403). A service-account token "
                "cannot upload documents: set RUDIX_DOCUMENTS_API_TOKEN to an API key with "
                "documents:write created by an owner or admin, or upload "
                f"{document.filename} once in the UI with the tag {_hash_tag(document)}."
            ) from None
        if exc.status == 409:
            raise BootstrapError(
                f"Uploading {document.filename} was refused (409): a document with the same "
                "content already exists without the CI tags. Delete it, or add the tags "
                f"{DOCUMENT_TAG} and {_hash_tag(document)} to it."
            ) from None
        raise _fail(f"Uploading {document.filename}", exc) from None
    return str(response["document_id"])


def _wait_indexed(api: Api, pending: dict[str, str], timeout: int, interval: int) -> None:
    """Poll ``GET /documents/{id}/status`` until every pending document is indexed."""
    deadline = time.monotonic() + timeout
    while pending:
        for document_id, filename in list(pending.items()):
            try:
                status = api.call("GET", f"/documents/{document_id}/status").get("status")
            except ApiError as exc:
                raise _fail(f"Reading the status of {filename}", exc) from None
            if status in READY_STATUSES:
                _info(f"Document indexed: {filename}")
                del pending[document_id]
            elif status in FAILED_STATUSES or status in GONE_STATUSES:
                raise BootstrapError(
                    f"Ingestion of {filename} ({document_id}) ended with status {status}. "
                    "Check the document in the UI, delete it, and rerun."
                )
        if not pending:
            return
        if time.monotonic() >= deadline:
            names = ", ".join(sorted(pending.values()))
            raise BootstrapError(f"Timed out after {timeout}s waiting for indexing of: {names}")
        time.sleep(interval)


def ensure_documents(
    api: Api, documents: tuple[DatasetDocument, ...], timeout: int, interval: int
) -> dict[str, str]:
    """Map each dataset document key to an indexed document id, uploading when needed."""
    ids: dict[str, str] = {}
    pending: dict[str, str] = {}
    for document in documents:
        found = _find_document(api, document)
        if found is not None:
            ids[document.key] = str(found["document_id"])
            if found.get("status") not in READY_STATUSES:
                pending[ids[document.key]] = document.filename
            _info(f"Document reused: {document.filename}")
            continue
        ids[document.key] = _upload(api, document)
        pending[ids[document.key]] = document.filename
        _info(f"Document uploaded: {document.filename}")
    _wait_indexed(api, pending, timeout, interval)
    return ids
