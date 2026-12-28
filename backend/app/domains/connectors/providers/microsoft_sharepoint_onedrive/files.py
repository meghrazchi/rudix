"""Which files are read, and in which format."""

from __future__ import annotations

from typing import Any

DEFAULT_MAX_FILE_SIZE_MB = 250
# Graph converts files up to this size only.
MAX_CONVERSION_BYTES = 2 * 1024 * 1024
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

PDF_EXPORT_FORMATS = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
}

MIME_TO_EXTENSION = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/x-markdown": ".md",
}


def allowed_file_types(credential: dict[str, Any]) -> set[str]:
    raw = credential.get("allowed_file_types") or credential.get("allowed_mime_types") or []
    if isinstance(raw, str):
        raw_values = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list):
        raw_values = [str(part).strip() for part in raw]
    else:
        raw_values = []
    return {value.lower() for value in raw_values if value}


def mime_candidates(mime_type: str | None) -> set[str]:
    if not mime_type:
        return set()
    normalized = mime_type.lower().strip()
    candidates = {normalized}
    extension = MIME_TO_EXTENSION.get(normalized)
    if extension:
        candidates.add(extension)
        candidates.add(extension.lstrip("."))
    return candidates


def type_allowed(
    *,
    allowed_types: set[str],
    original_mime: str | None,
    export_mime: str,
    filename: str | None = None,
) -> bool:
    if not allowed_types:
        return True

    candidates = set(mime_candidates(original_mime))
    candidates.update(mime_candidates(export_mime))
    if filename:
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix:
            candidates.add(suffix)
            candidates.add(f".{suffix}")
    return any(candidate in allowed_types for candidate in candidates)


def max_file_size_bytes(credential: dict[str, Any]) -> int:
    raw_mb = credential.get("max_file_size_mb")
    try:
        if raw_mb is None:
            return DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
        size_mb = int(raw_mb)
    except (TypeError, ValueError):
        return DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
    return max(1, size_mb) * 1024 * 1024


def permission_import_behavior(credential: dict[str, Any]) -> str:
    behavior = str(credential.get("permission_import_behavior") or "direct").strip().lower()
    return behavior if behavior in {"none", "direct"} else "direct"


def file_mime_type(item: dict[str, Any]) -> str | None:
    file_facet = item.get("file") or {}
    mime_type = file_facet.get("mimeType") or item.get("mimeType")
    if mime_type:
        return str(mime_type).strip().lower()
    return None


def is_folder(item: dict[str, Any]) -> bool:
    return bool(item.get("folder"))


def is_deleted(item: dict[str, Any]) -> bool:
    return "deleted" in item
