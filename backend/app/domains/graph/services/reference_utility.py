"""Optional model pass that picks among ambiguous reference matches (R14-05).

Off by default (``GRAPH_REFERENCE_UTILITY_RESOLUTION``). For one mention that matched
several documents, the organization's ``utility`` model is asked which file name the
mention means, or none. The mention and the file names are untrusted: they go between
random context markers, and the answer is accepted only as a whole number inside the
candidate range (anything else, including an error or a timeout, means "no choice"). The
call is traced by the provider layer under the ``utility`` task type; logs carry the
exception class only, never the mention or the names.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.logging import get_logger
from app.domains.chat.services.untrusted_context import (
    neutralise_markers,
    new_context_boundary,
    wrap_context,
)
from app.domains.graph.services.extraction_routing import (
    UTILITY_PROFILE,
    ExtractionRoute,
    resolve_extraction_route,
)

logger = get_logger("graph.reference_utility")

_SYSTEM = (
    "You match a reference found in a document to one of the organization's documents. "
    'Reply with JSON only: {"choice": N} where N is the number of the file name that the '
    'reference clearly names, or {"choice": 0} when none of them clearly does.'
)


def parse_choice(raw: str, count: int) -> int | None:
    """The 1-based choice in ``1..count``, or ``None`` (no choice, or an invalid answer)."""
    try:
        value = json.loads(raw).get("choice")
    except (ValueError, AttributeError):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= count:
        return None
    return value


class ReferenceUtilityResolver:
    """Resolves ambiguous mentions for one organization on its utility model."""

    def __init__(
        self,
        organization_id: UUID,
        session_factory: Callable[[], Any],
        *,
        route: ExtractionRoute | None = None,
    ) -> None:
        self._organization_id = organization_id
        self._session_factory = session_factory
        self._route = route

    async def _get_route(self) -> ExtractionRoute:
        if self._route is None:
            self._route = await resolve_extraction_route(
                self._organization_id,
                session_factory=self._session_factory,
                model_profile=UTILITY_PROFILE,
            )
        return self._route

    async def pick(self, mention: str, filenames: Sequence[str]) -> int | None:
        """Index (0-based) into ``filenames`` of the document the mention names, or ``None``."""
        from app.domains.chat.services.prompt_cache import untrusted_completion_request

        try:
            route = await self._get_route()
            boundary = new_context_boundary()
            listing = "\n".join(
                f"{number}. {neutralise_markers(name)}"
                for number, name in enumerate(filenames, start=1)
            )
            body = f"Reference: {neutralise_markers(mention)}\n\nFile names:\n{listing}"
            with llm_task(route.task_type):
                response = await asyncio.wait_for(
                    route.provider.complete(
                        untrusted_completion_request(
                            prompt=wrap_context(body, boundary),
                            system_message=_SYSTEM,
                            boundary=boundary,
                            model=route.model,
                            max_tokens=32,
                        )
                    ),
                    timeout=float(settings.graph_reference_utility_timeout_seconds),
                )
        except Exception as exc:
            logger.warning("graph.reference_utility.failed", error_type=type(exc).__name__)
            return None
        choice = parse_choice(str(response.content), len(filenames))
        return None if choice is None else choice - 1
