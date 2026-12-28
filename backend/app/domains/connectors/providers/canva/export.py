"""One design as a file: ask for its formats, start an export job, wait, download.

PDF keeps the text of pages; designs that only offer CSV (sheets) become CSV.
"""

from __future__ import annotations

import asyncio

from app.domains.connectors.providers.canva.client import (
    CanvaClient,
    CanvaForbiddenError,
    CanvaNotFoundError,
)
from app.domains.connectors.providers.canva.config import is_canva_id
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

_TYPES = {"pdf": "application/pdf", "csv": "text/csv"}
# Exponential backoff as Canva asks; together well inside the time limit of one sync call.
POLL_WAITS: tuple[float, ...] = (1, 2, 4, 8, 15, 15, 15, 15, 15, 15, 15, 15)
# The account may not export these; asking again does not help until something changes.
_NOT_ALLOWED = ("license_required", "approval_required")
_MAX_SHEETS = 50


async def export_design(
    client: CanvaClient, design_id: str, limit: int
) -> tuple[bytes, str, str] | None:
    """(content, file name, mime type), or None when this design cannot be had as a file."""
    try:
        file_type = await _file_type(client, design_id)
        if file_type is None:
            return None
        urls = await _run_job(client, design_id, file_type)
    except (CanvaForbiddenError, CanvaNotFoundError):
        return None
    if urls is None:
        return None
    content = await _fetch(client, urls, file_type, limit)
    if content is None:
        return None
    return content, f"{design_id}.{file_type}", _TYPES[file_type]


async def _file_type(client: CanvaClient, design_id: str) -> str | None:
    data = await client.get(f"/v1/designs/{design_id}/export-formats")
    formats = data.get("formats")
    if not isinstance(formats, dict):
        raise ConnectorProviderUnavailableError("The answer of Canva names no export formats.")
    return next((name for name in _TYPES if name in formats), None)


async def _run_job(client: CanvaClient, design_id: str, file_type: str) -> list[object] | None:
    data = await client.start_export(design_id, file_type)
    waits = iter(POLL_WAITS)
    while True:
        job = data.get("job")
        if not isinstance(job, dict):
            raise ConnectorProviderUnavailableError("The answer of Canva has no export job.")
        status = job.get("status")
        if status == "success":
            urls = job.get("urls")
            if not isinstance(urls, list) or not urls:
                raise ConnectorProviderUnavailableError("Canva named no file for an export.")
            return urls
        if status == "failed":
            error = job.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            if code in _NOT_ALLOWED:
                return None
            if code == "internal_failure":
                # A problem at Canva, not of the design: the engine tries again later.
                raise ConnectorProviderUnavailableError("Canva failed to export a design.")
            raise ConnectorContentError("Canva could not export a design.")
        job_id = job.get("id")
        if status != "in_progress" or not is_canva_id(job_id):
            raise ConnectorProviderUnavailableError("Canva sent an unreadable export job.")
        wait = next(waits, None)
        if wait is None:
            raise ConnectorProviderUnavailableError("Canva did not finish an export in time.")
        await asyncio.sleep(wait)
        data = await client.get(f"/v1/exports/{job_id}")


async def _fetch(
    client: CanvaClient, urls: list[object], file_type: str, limit: int
) -> bytes | None:
    """CSV has one file for each sheet; a PDF is one file."""
    if len(urls) > (1 if file_type == "pdf" else _MAX_SHEETS):
        raise ConnectorContentError("Canva split an export into more files than expected.")
    parts: list[bytes] = []
    left = limit
    for url in urls:
        part = await client.download(url, left)
        if part is None:
            return None
        left -= len(part)
        parts.append(part)
    content = b"\n".join(parts)
    if file_type == "pdf" and b"%PDF-" not in content[:1024]:
        raise ConnectorProviderUnavailableError("Canva sent something that is not a PDF.")
    return content
