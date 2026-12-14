"""Documents of the CI evaluation datasets: find, upload, and wait for indexing.

Used by ``ci/scripts/eval_bootstrap.py``. A dataset document is matched by its filename and
its content hash tag (``ci-eval-sha256:<hash>``); never prints document text.
"""

from __future__ import annotations

import time
import urllib.parse
import uuid
from typing import Any

from eval_api import PAGE_LIMIT, Api, ApiError, BootstrapError, _fail, _info, _warn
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


def _find_document(
    api: Api, document: DatasetDocument
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The document with this filename and content, and the CI-tagged older versions.

    Only documents carrying a ``ci-eval-sha256:`` tag are ever returned as superseded.
    """
    query = urllib.parse.urlencode({"search": document.filename, "limit": PAGE_LIMIT})
    try:
        listing = api.call("GET", f"/documents?{query}")
    except ApiError as exc:
        if exc.status == 401:
            raise BootstrapError(
                f"Listing documents for {document.filename} was refused (401): the token was "
                "rejected. If you revoked the documents API key, also delete the "
                "RUDIX_DOCUMENTS_API_TOKEN secret (the bootstrap then reads documents with "
                "RUDIX_API_TOKEN)."
            ) from None
        raise _fail(f"Listing documents for {document.filename}", exc) from None
    tag = _hash_tag(document)
    same_name = [
        item
        for item in listing.get("items") or []
        if item.get("filename") == document.filename and item.get("status") not in GONE_STATUSES
    ]
    matches = [item for item in same_name if tag in (item.get("tags") or [])]
    superseded = [
        item
        for item in same_name
        if tag not in (item.get("tags") or [])
        and any(str(t).startswith(HASH_TAG_PREFIX) for t in item.get("tags") or [])
    ]
    ready = [item for item in matches if item.get("status") in READY_STATUSES]
    pending = [item for item in matches if item.get("status") not in FAILED_STATUSES]
    if ready or pending:
        return (ready or pending)[0], superseded
    if matches:
        failed = matches[0]
        raise BootstrapError(
            f"Document {document.filename} ({failed.get('document_id')}) has status "
            f"{failed.get('status')}. Delete it in the UI so the next run uploads it again."
        )
    return None, superseded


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


def _delete_superseded(api: Api, superseded: dict[str, str]) -> None:
    """Delete older CI-tagged versions once the current ones are indexed.

    ``DELETE /documents/{id}`` needs ``documents:write`` on a credential that acts for a user
    (the documents API key); a refusal is a warning with the IDs, not a failure.
    """
    refused: list[str] = []
    for document_id, filename in superseded.items():
        try:
            api.call("DELETE", f"/documents/{document_id}")
        except ApiError as exc:
            if exc.status == 404:
                continue
            refused.append(f"{document_id} ({filename}, {exc.status})")
            continue
        _info(f"Superseded document deleted: {filename} ({document_id})")
    if refused:
        _warn(
            "Could not delete superseded CI documents: "
            + ", ".join(refused)
            + ". They still take part in retrieval. Delete them in the UI, or set "
            "RUDIX_DOCUMENTS_API_TOKEN to an API key with documents:write."
        )


def ensure_documents(
    api: Api, documents: tuple[DatasetDocument, ...], timeout: int, interval: int
) -> dict[str, str]:
    """Map each dataset document key to an indexed document id, uploading when needed.

    Once every current document is indexed, older CI-tagged versions of the same files
    (same filename, another content hash) are deleted.
    """
    ids: dict[str, str] = {}
    pending: dict[str, str] = {}
    superseded: dict[str, str] = {}
    for document in documents:
        found, older = _find_document(api, document)
        superseded.update({str(item["document_id"]): document.filename for item in older})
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
    _delete_superseded(api, superseded)
    return ids
