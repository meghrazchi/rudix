"""Which provider and model graph extraction runs on, and what it cost (R14-04).

``resolve_extraction_route(organization_id)`` binds the chat provider to the document's
organization (``ProviderContext``, R11-07), so its own key is used when it has one and the
platform key otherwise (D2), whatever the tenant context of the worker.

``GRAPH_EXTRACTION_MODEL_PROFILE`` picks the model:

- ``default`` (the default, unchanged behaviour): the deployment's default chat provider and
  its default model (``LLM_DEFAULT_PROVIDER``);
- ``utility``: the organization's ``utility`` profile (R12-02), which falls back to its chat
  profile until a cheaper helper model is configured. A profile that cannot be read keeps
  the default route.

``ExtractionUsage`` adds up the tokens and the catalogue cost of the calls one extraction
made, so the worker can record one usage event per document. Every call is also traced by
the provider layer (``trace_llm_call``) with the document id from the ``llm_task`` scope.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.chat.services.aux_llm import AuxRoute, resolve_aux_route, usage_from_response

logger = get_logger("graph.extraction_routing")

GRAPH_EXTRACTION_TASK = "graph_extraction"
UTILITY_PROFILE = "utility"


@dataclass(frozen=True)
class ExtractionRoute:
    """The provider of the extraction calls; ``model`` empty keeps the provider default."""

    provider: Any
    aux: AuxRoute
    model: str = ""
    task_type: str = GRAPH_EXTRACTION_TASK


@dataclass
class ExtractionUsage:
    """Tokens and cost of the completed calls of one extraction (no text)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    provider_key: str | None = None
    model_name: str | None = None

    def add(self, route: AuxRoute, response: Any) -> None:
        """Count one completed call; never raises (accounting must not fail the call)."""
        self.calls += 1
        try:
            usage = usage_from_response(route, response)
        except Exception as exc:
            logger.warning("graph.extraction_usage.unreadable", error_type=type(exc).__name__)
            return
        self.input_tokens += usage.prompt_tokens
        self.output_tokens += usage.completion_tokens
        self.cached_input_tokens += usage.cached_tokens
        self.cost_usd += usage.cost_usd or Decimal("0")
        self.provider_key = usage.provider_key
        self.model_name = usage.model_name

    def merge(self, other: ExtractionUsage) -> None:
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cached_input_tokens += other.cached_input_tokens
        self.cost_usd += other.cost_usd
        self.provider_key = other.provider_key or self.provider_key
        self.model_name = other.model_name or self.model_name


def default_extraction_route(provider: Any) -> ExtractionRoute:
    """The route of a caller that passes no route: ``provider`` with its default model."""
    return ExtractionRoute(provider=provider, aux=resolve_aux_route(None))


async def _utility_profile(
    session_factory: Callable[[], Any], organization_id: UUID
) -> ResolvedTaskProfile | None:
    from app.domains.ai.profile.schemas import TaskType
    from app.domains.ai.profile.service import (
        resolve_task_profile_cached,
        resolve_utility_profile_cached,
    )

    try:
        async with session_factory() as db:
            chat = await resolve_task_profile_cached(
                db, organization_id=organization_id, task_type=TaskType.chat
            )
            return await resolve_utility_profile_cached(
                db, organization_id=organization_id, chat_profile=chat
            )
    except Exception as exc:
        logger.warning(
            "graph.extraction_routing.profile_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return None


async def resolve_extraction_route(
    organization_id: UUID, *, session_factory: Callable[[], Any], model_profile: str | None = None
) -> ExtractionRoute:
    """The organization-bound provider (and model) the document's extraction runs on.

    ``model_profile`` overrides ``GRAPH_EXTRACTION_MODEL_PROFILE`` (the references pass asks
    for ``utility``).
    """
    from app.domains.ai.providers.context import ProviderContext
    from app.domains.ai.providers.factory import default_provider_factory

    profile = None
    if (model_profile or settings.graph_extraction_model_profile) == UTILITY_PROFILE:
        profile = await _utility_profile(session_factory, organization_id)
    aux = resolve_aux_route(profile)
    task_type = UTILITY_PROFILE if profile is not None else GRAPH_EXTRACTION_TASK
    provider = default_provider_factory.get_chat_provider_for(
        ProviderContext(organization_id=organization_id, task_type=task_type), aux.provider_key
    )
    return ExtractionRoute(
        provider=provider,
        aux=aux,
        model=profile.base_model if profile is not None else "",
        task_type=task_type,
    )
