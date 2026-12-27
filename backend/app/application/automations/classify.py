"""Is a passage about the topic? One small call for all close matches (AU-07).

The passages are untrusted text between markers. The reply is a list of numbers; anything
else counts as "not sure", which the result shows as "Maybe related".
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from app.application.automations.spending import Spending
from app.application.automations.utility_call import (
    call_utility,
    record_utility_usage,
    utility_profile,
)
from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.recipes.base import Passage
from app.domains.chat.services.untrusted_context import (
    neutralise_markers,
    new_context_boundary,
    wrap_context,
)

_MAX_CHARS = 800
_SYSTEM = (
    "You sort passages by topic. For each numbered passage decide if it is about the topic. "
    'Reply with JSON only: {"about": [numbers], "not_about": [numbers]}. '
    "Leave a number out when you are not sure."
)


def read_reply(data: dict[str, Any] | None, count: int) -> list[bool | None]:
    """``True``, ``False``, or ``None`` (not sure) per passage; a number named twice is not
    sure."""

    def numbers(key: str) -> set[int]:
        values = (data or {}).get(key)
        listed = values if isinstance(values, list) else []
        return {v for v in listed if isinstance(v, int) and not isinstance(v, bool)}

    about, not_about = numbers("about"), numbers("not_about")
    return [None if (n in about) == (n in not_about) else n in about for n in range(1, count + 1)]


async def classify_passages(
    *,
    topic: str,
    passages: Sequence[Passage],
    principal: AuthenticatedPrincipal,
    automation_id: UUID,
    run_id: UUID,
    spending: Spending,
    session_factory: Callable[[], Any],
) -> list[bool | None]:
    organization_id = spending.organization_id
    async with session_factory() as session:
        profile = await utility_profile(session, organization_id)
        await session.commit()
    boundary = new_context_boundary()
    blocks = "\n".join(
        wrap_context(f"[{number}] {neutralise_markers(passage.text[:_MAX_CHARS])}", boundary)
        for number, passage in enumerate(passages, start=1)
    )
    reply = await call_utility(
        profile=profile,
        system=_SYSTEM,
        prompt=f"Topic: {neutralise_markers(topic)}\n\n{blocks}",
        boundary=boundary,
        task="automation_topic",
        max_tokens=200,
    )
    spending.add(
        calls=1,
        input_tokens=reply.usage.prompt_tokens,
        output_tokens=reply.usage.completion_tokens,
        cost_usd=reply.usage.cost_usd,
    )
    async with session_factory() as session:
        await record_utility_usage(
            session,
            organization_id=organization_id,
            user_id=UUID(principal.user_id),
            usage=reply.usage,
            metadata={
                "stage": "topic",
                "automation_id": str(automation_id),
                "automation_run_id": str(run_id),
            },
        )
        await session.commit()
    return read_reply(reply.data, len(passages))
