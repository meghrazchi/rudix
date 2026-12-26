"""Question rules of an evaluation dataset (1.8.0, R18-04).

Pure helpers (no I/O) that read the additive question fields with their legacy fallbacks:

- ``expected_sources``: a list of document, page and optional chunk references. The single
  ``expected_document_id`` and ``expected_page_number`` read as a one-element list while no
  sources are stored.
- ``expected_behavior``: ``answer``, ``refuse`` or ``clarify``. Unset keeps today's rule: no
  expected answer means the question should be refused.
- ``split``: ``dev`` or ``test``; unset reads as ``test`` (existing datasets keep feeding gates).
- ``weight``: unset reads as 1.0.

The same functions build and read the question entries of a dataset version snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

BEHAVIOR_ANSWER = "answer"
BEHAVIOR_REFUSE = "refuse"
BEHAVIOR_CLARIFY = "clarify"
BEHAVIORS = (BEHAVIOR_ANSWER, BEHAVIOR_REFUSE, BEHAVIOR_CLARIFY)
SPLIT_DEV = "dev"
SPLIT_TEST = "test"
SPLITS = (SPLIT_DEV, SPLIT_TEST)
DEFAULT_SPLIT = SPLIT_TEST
DEFAULT_WEIGHT = 1.0
LANGUAGES = ("en", "de", "es", "fr")
MAX_SOURCES = 20
MAX_LIST_ITEMS = 50
MAX_LIST_ITEM_LENGTH = 500
SNAPSHOT_FORMAT = 2


@dataclass(frozen=True)
class ExpectedSource:
    """One expected reference. ``document_id`` is None for a page-only legacy reference."""

    document_id: UUID | None = None
    page_number: int | None = None
    chunk_id: str | None = None
    document_version_id: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "document_id": str(self.document_id) if self.document_id else None,
            "page_number": self.page_number,
            "chunk_id": self.chunk_id,
            "document_version_id": self.document_version_id,
        }


class QuestionRulesLike(Protocol):
    @property
    def expected_document_id(self) -> UUID | None: ...
    @property
    def expected_page_number(self) -> int | None: ...
    @property
    def expected_answer(self) -> str | None: ...
    @property
    def expected_sources(self) -> list[Any] | None: ...
    @property
    def expected_behavior(self) -> str | None: ...
    @property
    def split(self) -> str | None: ...
    @property
    def weight(self) -> float | None: ...


def _uuid_or_none(value: Any) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value.strip())
        except ValueError:
            return None
    return None


def _positive_int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 1 else None


def _short_text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()[:128]
    return None


def parse_source(raw: Any) -> ExpectedSource | None:
    """A stored or submitted entry; None when it holds no document, page or chunk."""
    if not isinstance(raw, dict):
        return None
    source = ExpectedSource(
        document_id=_uuid_or_none(raw.get("document_id")),
        page_number=_positive_int_or_none(raw.get("page_number")),
        chunk_id=_short_text(raw.get("chunk_id")),
        document_version_id=_short_text(raw.get("document_version_id")),
    )
    if source.document_id is None and source.page_number is None and source.chunk_id is None:
        return None
    return source


def parse_sources(raw: Any) -> list[ExpectedSource]:
    if not isinstance(raw, list):
        return []
    parsed = (parse_source(item) for item in raw)
    return [source for source in parsed if source is not None][:MAX_SOURCES]


def legacy_source(question: QuestionRulesLike) -> ExpectedSource | None:
    """The single document and page of a question that has no stored sources."""
    document_id = getattr(question, "expected_document_id", None)
    page_number = getattr(question, "expected_page_number", None)
    if document_id is None and page_number is None:
        return None
    return ExpectedSource(document_id=document_id, page_number=page_number)


def effective_sources(question: QuestionRulesLike) -> list[ExpectedSource]:
    """Stored sources, else the legacy single reference as a one-element list."""
    stored = parse_sources(getattr(question, "expected_sources", None))
    if stored:
        return stored
    legacy = legacy_source(question)
    return [legacy] if legacy is not None else []


def source_document_ids(question: QuestionRulesLike) -> list[UUID]:
    """Distinct expected documents in order (the memory survives a deleted document)."""
    seen: list[UUID] = []
    for source in effective_sources(question):
        if source.document_id is not None and source.document_id not in seen:
            seen.append(source.document_id)
    return seen


def effective_behavior(question: QuestionRulesLike) -> str:
    """The expected behavior; unset: refuse when there is no expected answer, else answer."""
    behavior = getattr(question, "expected_behavior", None)
    if behavior in BEHAVIORS:
        return str(behavior)
    has_answer = bool((getattr(question, "expected_answer", None) or "").strip())
    return BEHAVIOR_ANSWER if has_answer else BEHAVIOR_REFUSE


def effective_split(question: QuestionRulesLike) -> str:
    split = getattr(question, "split", None)
    return split if split in SPLITS else DEFAULT_SPLIT


def effective_weight(question: QuestionRulesLike) -> float:
    weight = getattr(question, "weight", None)
    if isinstance(weight, int | float) and not isinstance(weight, bool) and weight > 0:
        return float(weight)
    return DEFAULT_WEIGHT


def clean_text_list(raw: Any) -> list[str] | None:
    """Trimmed, de-duplicated short strings; None when nothing is left."""
    if not isinstance(raw, list):
        return None
    cleaned: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            text = item.strip()[:MAX_LIST_ITEM_LENGTH]
            if text not in cleaned:
                cleaned.append(text)
    return cleaned[:MAX_LIST_ITEMS] or None


def sources_to_json(sources: list[ExpectedSource]) -> list[dict[str, Any]] | None:
    return [source.to_json() for source in sources[:MAX_SOURCES]] or None


def sync_reference_fields(
    question: Any,
    *,
    sources: list[ExpectedSource] | None,
    legacy_touched: bool,
) -> None:
    """Keep ``expected_sources`` and the legacy document and page in step on every write.

    Explicit ``sources`` win: they are stored and the first one fills the legacy fields (older
    readers keep working). Otherwise a write to the legacy fields stores the one-element
    list, which is what remembers the document id after a document delete sets the foreign
    key to NULL.
    """
    if sources is not None:
        question.expected_sources = sources_to_json(sources)
        first = next((s for s in sources if s.document_id is not None), None)
        question.expected_document_id = first.document_id if first is not None else None
        question.expected_page_number = (
            first.page_number
            if first is not None
            else next((s.page_number for s in sources if s.page_number is not None), None)
        )
        return
    if legacy_touched:
        legacy = legacy_source(question)
        stored = parse_sources(getattr(question, "expected_sources", None))
        if stored:
            # A multi-source question keeps its other sources: only the first one follows the
            # legacy fields (R18-04 review).
            document_id = legacy.document_id if legacy is not None else None
            page_number = legacy.page_number if legacy is not None else None
            rewritten, _index = rewrite_first_source(stored, document_id, page_number)
            question.expected_sources = sources_to_json(rewritten) if rewritten else None
            return
        question.expected_sources = sources_to_json([legacy]) if legacy is not None else None


def rewrite_first_source(
    stored: list[ExpectedSource], document_id: UUID | None, page_number: int | None
) -> tuple[list[ExpectedSource], int]:
    """A write to the legacy document and page of a question that has stored sources only
    changes the first source that names a document (the one the legacy fields mirror).
    Returns the new list and the index of the rewritten entry. The chunk and the recorded
    document version are kept only while the document stays the same; an entry left empty is
    dropped."""
    index = next((i for i, source in enumerate(stored) if source.document_id is not None), 0)
    first = stored[index]
    same = first.document_id == document_id
    updated = ExpectedSource(
        document_id=document_id,
        page_number=page_number,
        chunk_id=first.chunk_id if same else None,
        document_version_id=first.document_version_id if same else None,
    )
    if updated.document_id is None and updated.page_number is None and updated.chunk_id is None:
        return [*stored[:index], *stored[index + 1 :]], index
    return [*stored[:index], updated, *stored[index + 1 :]], index


def question_to_snapshot(question: Any) -> dict[str, Any]:
    """The entry of one question in a dataset version snapshot (JSON safe, full rules)."""
    sources = effective_sources(question)
    return {
        "id": str(question.id),
        "question": question.question,
        "expected_answer": question.expected_answer,
        "expected_document_id": (
            str(question.expected_document_id) if question.expected_document_id else None
        ),
        "expected_page_number": question.expected_page_number,
        "difficulty": question.difficulty,
        "metadata": dict(question.metadata_json or {}),
        "question_language": question.question_language,
        "expected_answer_language": question.expected_answer_language,
        "source_language": question.source_language,
        "translation_notes": question.translation_notes,
        "expected_sources": sources_to_json(sources),
        "expected_behavior": question.expected_behavior,
        "required_facts": question.required_facts,
        "forbidden_content": question.forbidden_content,
        "weight": question.weight,
        "split": question.split,
    }


def snapshot_questions(snapshot: Any) -> list[dict[str, Any]] | None:
    """The question entries of a version snapshot; None for a version published before
    snapshots held questions (format 1)."""
    if not isinstance(snapshot, dict) or snapshot.get("snapshot_format") != SNAPSHOT_FORMAT:
        return None
    entries = snapshot.get("questions")
    if not isinstance(entries, list):
        return None
    return [entry for entry in entries if isinstance(entry, dict)]
