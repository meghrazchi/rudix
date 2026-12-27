"""One small, bounded call to the utility model outside the chat pipeline (AU-07, AU-09).

Used to sort close topic matches and to read a sentence a person typed. The reply is JSON
that the caller checks field by field; nothing in it can choose a tool, a person, or a source.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.stages.automation_stages import AUTOMATION_USAGE_TAG
from app.application.chat.quota import record_chat_token_usage
from app.core.llm_call_context import llm_task
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.ai.profile.schemas import ResolvedTaskProfile, TaskType
from app.domains.ai.profile.service import (
    resolve_task_profile_cached,
    resolve_utility_profile_cached,
)
from app.domains.ai.providers.errors import InvalidProviderResponseError
from app.domains.chat.services.aux_llm import (
    AuxCallUsage,
    complete_output,
    resolve_aux_route,
    usage_from_response,
)
from app.domains.chat.services.prompt_cache import untrusted_completion_request

UTILITY_USAGE_EVENT = "automation.utility"
_usage = UsageRepository()


@dataclass(frozen=True)
class UtilityReply:
    """``data`` is ``None`` when the reply was not a JSON object."""

    data: dict[str, Any] | None
    usage: AuxCallUsage


async def utility_profile(session: AsyncSession, organization_id: UUID) -> ResolvedTaskProfile:
    chat = await resolve_task_profile_cached(
        session, organization_id=organization_id, task_type=TaskType.chat
    )
    return await resolve_utility_profile_cached(
        session, organization_id=organization_id, chat_profile=chat
    )


def _provider(provider_key: str | None) -> Any:
    from app.domains.ai.providers.factory import default_provider_factory

    return default_provider_factory.get_chat_provider(provider_key)


def parse_object(raw: str) -> dict[str, Any] | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(raw[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def call_utility(
    *,
    profile: ResolvedTaskProfile,
    system: str,
    prompt: str,
    boundary: str,
    task: str,
    max_tokens: int,
) -> UtilityReply:
    route = resolve_aux_route(profile)
    request = untrusted_completion_request(
        prompt=prompt,
        system_message=system,
        boundary=boundary,
        model=route.model_name,
        json_mode=True,
        max_tokens=max_tokens,
    )
    with llm_task(task):
        response = await _provider(route.provider_key).complete(request)
    usage = usage_from_response(route, response)
    try:
        data = parse_object(complete_output(response))
    except InvalidProviderResponseError:  # cut at its token limit: what is left must not be used
        data = None
    return UtilityReply(data=data, usage=usage)


async def record_utility_usage(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    usage: AuxCallUsage,
    metadata: dict[str, Any],
) -> None:
    await _usage.create_usage_event(
        session,
        organization_id=organization_id,
        user_id=user_id,
        event_type=UTILITY_USAGE_EVENT,
        model_name=usage.model_name,
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cost_usd=usage.cost_usd,
        provider_key=usage.provider_key,
        task_type="utility",
        metadata={"usage_tag": AUTOMATION_USAGE_TAG, **metadata},
    )
    await record_chat_token_usage(
        session, organization_id=organization_id, total_tokens=usage.total_tokens
    )
