"""A3: tell when a document about a topic appears or changes (AU-07).

1. Documents that are new or changed since the last run.
2. Those that contain all words of the topic are matches; no model.
3. The others are searched by meaning. Close passages go to one small call that sorts them;
   what it is not sure about is shown as "Maybe related".
"""

from __future__ import annotations

import re
from uuid import UUID

from pydantic import Field, field_validator
from sqlalchemy import select

from app.core.config import settings
from app.domains.automations.recipes.base import (
    Outcome,
    Part,
    Passage,
    Recipe,
    RecipeSettings,
    RunContext,
    SourceRef,
)
from app.domains.automations.recipes.parts import figure_part
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.change_list import Change, list_changes
from app.models.automation_result import AutomationPartType
from app.models.document import DocumentChunk

VERSION = 1
_BATCH = 200
_CHUNKS_PER_DOCUMENT = 20
_QUOTE_CHARS = 300
_WORD = re.compile(r"\w+")
MATCH, MAYBE = "match", "maybe"


class TopicSettings(RecipeSettings):
    topic: str = Field(min_length=2, max_length=200)

    @field_validator("topic")
    @classmethod
    def _has_words(cls, value: str) -> str:
        text = " ".join(value.split())
        if len(text) < 2 or not _WORD.search(text):
            raise ValueError("write a topic")
        return text


def topic_words(topic: str) -> list[str]:
    """The words that must all occur; short ones ("of", "in") only when nothing else is left."""
    words = list(dict.fromkeys(_WORD.findall(topic.casefold())))
    return [word for word in words if len(word) > 3 or word.isdigit()] or words


def contains(text: str, words: list[str]) -> bool:
    present = set(_WORD.findall(text.casefold()))
    return all(word in present for word in words)


def quote(text: str, words: list[str]) -> str:
    """The text around the first word of the topic, cut at spaces."""
    clean = " ".join(text.split())
    if len(clean) <= _QUOTE_CHARS:
        return clean
    found = re.search("|".join(re.escape(word) for word in words), clean, re.IGNORECASE)
    start = max(0, found.start() - _QUOTE_CHARS // 3) if found else 0
    piece = clean[start : start + _QUOTE_CHARS]
    if start:
        piece = piece.split(" ", 1)[-1]
    if start + _QUOTE_CHARS < len(clean):
        piece = piece.rsplit(" ", 1)[0]
    return piece


async def _by_words(
    ctx: RunContext, changes: list[Change], words: list[str]
) -> dict[UUID, Passage]:
    """One passage per document that has all words, in its title or in one passage."""
    titles = {change.facts.document_id: change.facts.title for change in changes}
    ids = list(titles)
    found: dict[UUID, Passage] = {}
    for start in range(0, len(ids), _BATCH):
        batch = ids[start : start + _BATCH]
        query = select(
            DocumentChunk.document_id,
            DocumentChunk.id,
            DocumentChunk.text,
            DocumentChunk.page_number,
        ).where(
            DocumentChunk.organization_id == ctx.organization_id,
            DocumentChunk.document_id.in_(batch),
        )
        for word in words:
            query = query.where(DocumentChunk.text.icontains(word, autoescape=True))
        async with ctx.sessions() as session:
            rows = await session.execute(
                query.order_by(DocumentChunk.document_id, DocumentChunk.chunk_index).limit(
                    _BATCH * _CHUNKS_PER_DOCUMENT
                )
            )
            for document_id, chunk_id, text, page in rows.all():
                if document_id not in found and contains(text, words):
                    found[document_id] = Passage(
                        document_id, chunk_id, titles[document_id], text, page
                    )
    return found


async def _by_meaning(
    ctx: RunContext, topic: str, document_ids: list[UUID]
) -> list[tuple[Passage, str]]:
    """The best passage per document, sorted by one small call."""
    best: dict[UUID, Passage] = {}
    allowed = set(document_ids)
    for passage in await ctx.tools.search(topic, document_ids=document_ids):
        if (
            passage.document_id in allowed
            and passage.score >= settings.automation_topic_min_similarity
        ):
            known = best.get(passage.document_id)
            if known is None or passage.score > known.score:
                best[passage.document_id] = passage
    close = sorted(best.values(), key=lambda passage: -passage.score)
    close = close[: settings.automation_summary_max_passages]
    if not close:
        return []
    verdicts = await ctx.tools.classify(topic, close)
    return [
        (passage, MATCH if verdict else MAYBE)
        for passage, verdict in zip(close, verdicts, strict=True)
        if verdict is not False
    ]


def _part(change: Change, group: str, words: list[str], passage: Passage | None) -> Part:
    return Part(
        type=AutomationPartType.list,
        content={
            "group": group,
            "document_id": str(change.facts.document_id),
            "title": change.facts.title,
            "at": change.at.isoformat(),
            "quote": quote(passage.text, words) if passage else None,
            "page": passage.page if passage else None,
            "chunk_id": str(passage.chunk_id) if passage else None,
        },
        sources=(SourceRef(change.facts.document_id),),
    )


async def run(ctx: RunContext) -> Outcome:
    chosen: TopicSettings = ctx.settings
    words = topic_words(chosen.topic)
    changes = await list_changes(ctx, chosen.scope)
    by_id = {change.facts.document_id: change for change in changes.items}
    by_words = await _by_words(ctx, list(changes.items), words)
    matches: dict[UUID, tuple[str, Passage | None]] = {
        document_id: (MATCH, by_words.get(document_id))
        for document_id, change in by_id.items()
        if document_id in by_words or contains(change.facts.title, words)
    }
    # Oldest first, so that what does not fit now is looked at in the next run.
    rest = [document_id for document_id in reversed(by_id) if document_id not in matches]
    looked_at = rest[: settings.automation_max_changed_documents]
    later = set(rest[settings.automation_max_changed_documents :])
    if looked_at:
        for passage, group in await _by_meaning(ctx, chosen.topic, looked_at):
            matches[passage.document_id] = (group, passage)
    changes = changes.leave_out(later)

    ordered = [key for key in by_id if key in matches and matches[key][0] == MATCH]
    ordered += [key for key in by_id if key in matches and matches[key][0] == MAYBE]
    shown = ordered[: settings.automation_max_list_items]
    parts = [_part(by_id[key], matches[key][0], words, matches[key][1]) for key in shown]
    if len(ordered) > len(shown):
        parts.append(figure_part("more", len(ordered) - len(shown)))
    if matches and later:
        parts.append(figure_part("not_looked_at", len(later)))
    groups = [group for group, _ in matches.values()]
    return Outcome(
        news=bool(matches),
        parts=tuple(parts),
        counts={"matches": groups.count(MATCH), "maybe": groups.count(MAYBE)},
        documents_checked=changes.checked,
        documents_changed=len(changes.items),
        memory={"told": changes.told} if changes.seen is None else {},
        seen=changes.seen,
    )


TOPIC_WATCH = Recipe(
    key="topic_watch",
    version=VERSION,
    settings_model=TopicSettings,
    schedules=("on_change", "daily", "weekdays", "weekly", "manual"),
    default_schedule=Schedule(kind="on_change", at_most="daily"),
    run=run,
    wake_on=frozenset({"documents"}),
)
