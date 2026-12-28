"""Reads one topic with its posts, and decides whether it belongs to what is synced."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.discourse.client import DiscourseClient
from app.domains.connectors.providers.discourse.normalizer import is_shown
from app.domains.connectors.services.provider_adapter import ConnectorContentError

POSTS_PER_REQUEST = 50
# At most 20 more requests for one topic.
MAX_POSTS = 1000


@dataclass(frozen=True)
class Topic:
    row: dict[str, Any]
    category: int
    first: list[dict[str, Any]]
    # Ids of the posts the first answer did not hold.
    rest: list[int]
    truncated: bool


def _posts(data: dict[str, Any]) -> list[dict[str, Any]]:
    stream = data.get("post_stream")
    posts = stream.get("posts") if isinstance(stream, dict) else None
    if not isinstance(posts, list):
        raise ConnectorContentError("The topic has no readable posts.")
    return [post for post in posts if isinstance(post, dict)]


async def open_topic(client: DiscourseClient, number: int) -> Topic | None:
    """None when the topic is not for every reader of its category: deleted, unlisted, a
    private message or a shared draft, or without a post to show."""
    data = await client.get(f"/t/{number}.json")
    category = data.get("category_id")
    if (
        data.get("id") != number
        or data.get("archetype") != "regular"
        or data.get("visible") is not True
        or data.get("deleted_at") is not None
        or data.get("is_shared_draft")
        or type(category) is not int
    ):
        return None
    first = _posts(data)
    stream = data["post_stream"].get("stream")
    have = {post.get("id") for post in first}
    truncated = not isinstance(stream, list)
    rest = [value for value in stream or [] if type(value) is int and value not in have]
    if len(rest) > MAX_POSTS - len(first):
        rest, truncated = rest[: max(0, MAX_POSTS - len(first))], True
    if not rest and not truncated and not any(is_shown(post) for post in first):
        return None
    return Topic(data, category, first, rest, truncated)


async def read_posts(client: DiscourseClient, topic: Topic) -> list[dict[str, Any]]:
    """All posts of the topic that every reader sees."""
    number = topic.row["id"]
    posts = list(topic.first)
    for start in range(0, len(topic.rest), POSTS_PER_REQUEST):
        wanted = topic.rest[start : start + POSTS_PER_REQUEST]
        data = await client.get(f"/t/{number}/posts.json", [("post_ids[]", i) for i in wanted])
        posts += _posts(data)
    shown = {post["id"]: post for post in posts if is_shown(post)}
    return list(shown.values())
