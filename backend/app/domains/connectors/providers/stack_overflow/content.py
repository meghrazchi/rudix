"""Reads one question, article or collection with everything that belongs to its text."""

from __future__ import annotations

import json
from typing import Any

from app.domains.connectors.providers.stack_overflow.client import StackClient
from app.domains.connectors.providers.stack_overflow.normalizer import (
    Answer,
    Row,
    article_text,
    collection_text,
    question_text,
)
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

PATHS = {"question": "/questions", "article": "/articles", "collection": "/collections"}
# A question with more answers than this is not a question any more.
MAX_ANSWERS = 300


def is_live(kind: str, row: Row) -> bool:
    """Not deleted, and for an article not a draft."""
    if row.get("isDeleted") is True:
        return False
    return kind != "article" or row.get("state") in (None, "published")


def fingerprint(kind: str, row: Row) -> str | None:
    """What a list says about an item. None: the list cannot tell a change of its text."""
    if kind == "collection":
        return None
    tags = sorted(str(tag.get("name")) for tag in row.get("tags") or [] if isinstance(tag, dict))
    parts = [
        row.get(name)
        for name in (
            "title",
            "lastActivityDate",
            "lastEditDate",
            "answerCount",
            "commentCount",
            "score",
            "isAnswered",
            "isClosed",
            "isObsolete",
            "type",
        )
    ]
    return hash_text(json.dumps([parts, tags], default=str))[:16]


def _has_comments(row: Row) -> bool:
    return row.get("commentCount") != 0


async def _answers(client: StackClient, question: int) -> list[Answer]:
    rows: list[dict[str, Any]] = []
    number, more = 1, True
    while more:
        page = await client.page(
            f"/questions/{question}/answers", number, sort="creation", order="asc"
        )
        rows += page.rows
        number, more = number + 1, page.more
        if len(rows) > MAX_ANSWERS or number > MAX_ANSWERS:
            raise ConnectorContentError("The question has too many answers.")
    answers = []
    for row in {row["id"]: row for row in rows}.values():
        if row.get("isDeleted") is True:
            continue
        path = f"/questions/{question}/answers/{row['id']}/comments"
        answers.append(Answer(row, await client.array(path) if _has_comments(row) else []))
    return answers


async def read_text(client: StackClient, kind: str, row: Row) -> str:
    """The whole document of one item; ``row`` is from a list or from ``read_row``."""
    number = row["id"]
    if kind == "collection":
        detail = await client.record(f"/collections/{number}")
        if detail.get("isDeleted") is True or not isinstance(detail.get("content"), list):
            raise ConnectorContentError("The collection could not be read.")
        return collection_text(detail)
    path = f"{PATHS[kind]}/{number}/comments"
    comments = await client.array(path) if _has_comments(row) else []
    if kind == "article":
        return article_text(row, comments)
    return question_text(row, comments, await _answers(client, number))


async def read_row(client: StackClient, kind: str, number: int) -> dict[str, Any] | None:
    """One item by id; None when it is deleted or a draft."""
    row = await client.record(f"{PATHS[kind]}/{number}")
    if row.get("id") != number:
        raise ConnectorProviderUnavailableError("Stack Overflow answered with another record.")
    return row if is_live(kind, row) else None
