"""Document pipeline errors and small parsing helpers (R06-01; moved from document_tasks)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.document_errors import build_document_error_details
from app.workers.base_task import PermanentTaskError, TransientTaskError


def _restore(error_class: Any, message: str, details: dict[str, Any]) -> Exception:
    error: Exception = error_class(
        stage=details["stage"], code=details["code"], category=details["category"], message=message
    )
    return error


class _PicklableError(Exception):
    """Celery pickles a task's exception for its failure handler. The default needs positional
    arguments; without this, Celery replaces the error with its base class and the document
    shows an unknown error that must not be retried."""

    error_details: dict[str, Any]

    def __reduce__(self) -> tuple[Any, ...]:
        return (
            _restore,
            (type(self), str(self), self.error_details),
            {"error_details": self.error_details},
        )


class DocumentPipelinePermanentError(_PicklableError, PermanentTaskError):
    def __init__(self, *, stage: str, code: str, category: str, message: str) -> None:
        super().__init__(message)
        self.error_details = build_document_error_details(
            stage=stage,
            code=code,
            category=category,
            retryable=False,
            message=message,
        )


class DocumentPipelineTransientError(_PicklableError, TransientTaskError):
    def __init__(self, *, stage: str, code: str, category: str, message: str) -> None:
        super().__init__(message)
        self.error_details = build_document_error_details(
            stage=stage,
            code=code,
            category=category,
            retryable=True,
            message=message,
        )


def parse_uuid(value: str) -> UUID:
    return UUID(value)


def parse_optional_uuid(value: str | None) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


def safe_duration_ms(*, started_at: datetime, ended_at: datetime) -> int:
    return max(int((ended_at - started_at).total_seconds() * 1000), 0)


def parse_document_id(document_id: str) -> UUID:
    try:
        return parse_uuid(document_id)
    except ValueError as exc:
        raise DocumentPipelinePermanentError(
            stage="resolve_document",
            code="INVALID_DOCUMENT_ID",
            category="validation",
            message=f"Invalid document_id: {document_id}",
        ) from exc


def document_not_found(document_id: str) -> DocumentPipelinePermanentError:
    return DocumentPipelinePermanentError(
        stage="resolve_document",
        code="DOCUMENT_NOT_FOUND",
        category="validation",
        message=f"Document not found: {document_id}",
    )
