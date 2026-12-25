"""D21: document text of an evaluation item is shown only to who may open its sources.

Checked against the caller's **current** document access, once for all items of a response.
Passages of a document the caller cannot open lose their text and keep their metadata. The
generated answer, judge rationales and claims can quote any passage the answer was built
from, so they are withheld when one of those documents is closed to the caller, or when an
answer has no recorded sources. Agent tools read documents without listing them, so agent
answers are withheld from everyone without the document bypass. Owners and admins see
everything that still exists.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.agents.services.document_access import (
    bypasses_document_policy,
    filter_authorized_documents,
)
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.evaluations.executors.types import PIPELINE_AGENT
from app.models.enums import DocumentStatus

_TEXT_KEYS = frozenset({"text_snippet", "text", "snippet", "quote"})
_ANSWER_LISTS = ("selected_chunks", "citations")
_GONE = (
    DocumentStatus.delete_requested.value,
    DocumentStatus.deleting.value,
    DocumentStatus.deleted.value,
)
_BATCH = 500
_documents = DocumentRepository()


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except ValueError:
        return None


def _entries(details: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = details.get(key)
    return [e for e in value if isinstance(e, Mapping)] if isinstance(value, list) else []


def source_ids(details: Mapping[str, Any]) -> set[UUID]:
    found = set()
    for key in ("retrieved_chunks", *_ANSWER_LISTS):
        for entry in _entries(details, key):
            if (document_id := _uuid(entry.get("document_id"))) is not None:
                found.add(document_id)
    return found


async def viewable_documents(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    document_ids: Iterable[UUID],
) -> set[UUID]:
    """The ids among ``document_ids`` that exist and the caller may view now."""
    wanted = sorted(set(document_ids), key=str)
    allowed: set[UUID] = set()
    for start in range(0, len(wanted), _BATCH):
        documents = await _documents.get_documents_by_ids(
            session,
            document_ids=wanted[start : start + _BATCH],
            organization_id=organization_id,
        )
        present = [d for d in documents if d.status not in _GONE]
        kept = await filter_authorized_documents(
            session,
            principal=principal,
            organization_id=organization_id,
            documents=present,
            action=Action.view,
        )
        allowed.update(d.id for d in kept)
    return allowed


class SourceAccess:
    """One response's view of the documents its items quote."""

    def __init__(self, principal: AuthenticatedPrincipal, viewable: set[UUID]) -> None:
        self.viewable = viewable
        self.bypass = bypasses_document_policy(principal)

    @classmethod
    async def load(
        cls,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        details: Sequence[Mapping[str, Any] | None],
    ) -> SourceAccess:
        wanted: set[UUID] = set()
        for entry in details:
            wanted |= source_ids(entry or {})
        viewable = await viewable_documents(
            session, principal=principal, organization_id=organization_id, document_ids=wanted
        )
        return cls(principal, viewable)

    def answer_restricted(self, details: Mapping[str, Any] | None) -> bool:
        details = details or {}
        agent = details.get("pipeline") == PIPELINE_AGENT or "tools_called" in details
        if agent and not self.bypass:
            # Only cited documents are recorded, not everything the tools read: fail closed.
            return True
        used = [
            _uuid(entry.get("document_id"))
            for key in _ANSWER_LISTS
            for entry in _entries(details, key)
        ]
        if used:
            return any(document_id not in self.viewable for document_id in used)
        if self.bypass or details.get("not_found"):
            return False
        # No recorded source: what the answer quotes cannot be checked.
        return True

    def redact(self, details: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
        """``(details without text the caller may not read, answer withheld)``."""
        restricted = self.answer_restricted(details)
        out = dict(details or {})
        for key in ("retrieved_chunks", *_ANSWER_LISTS):
            if key in out:
                out[key] = [
                    dict(entry)
                    if _uuid(entry.get("document_id")) in self.viewable
                    else {k: v for k, v in entry.items() if k not in _TEXT_KEYS}
                    for entry in _entries(out, key)
                ]
        judge = out.get("judge")
        if restricted and isinstance(judge, Mapping):
            metrics = judge.get("metrics")
            out["judge"] = {
                **judge,
                "metrics": {
                    name: {**block, "rationale": "", "claims": []}
                    for name, block in (metrics if isinstance(metrics, Mapping) else {}).items()
                    if isinstance(block, Mapping)
                },
            }
        return out, restricted
