"""Every exit of content from Rudix, one function each (R19-07).

============================  =========================================================
exit                          caller
============================  =========================================================
answer in Slack or Teams      ``interfaces/http/bots.py`` (posted, and in the response)
answer, chat, trace links     ``chat_answer_shares.py``, ``chat_shares.py``, ``agent_runs.py``
webhook with content          ``domains/webhooks/services/event_delivery.py``
tool that writes, and every   ``domains/agents/services/tool_executor.py``
external MCP tool
answer inside Rudix           the chat's verify stage, with ``AI_SECURITY_GUARD_CHAT_ANSWERS``
============================  =========================================================

``tests/test_ai_outbound_exits_r19_07.py`` fails when a new sender appears that calls none
of them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_sources import (
    SharedContent,
    bot_send_event,
    is_external,
    surface_of,
    tool_event,
    webhook_event,
)
from app.application.ai_security.outbound_guard import Verdict, check
from app.application.ai_security.outbound_texts import TextLoader, content_of, leaves, ready
from app.auth.models import AuthenticatedPrincipal
from app.domains.ai_security.schemas.activity import ActivityEventPayload, as_uuid
from app.domains.bots.schemas.bots import BotAskResponse
from app.domains.bots.services.rendering import SOURCES_HEADING, BotResponseRenderer
from app.models.ai_activity import ActivityKind, DestinationType

if TYPE_CHECKING:
    from app.domains.agents.schemas import ToolCall, ToolSpec

_renderer = BotResponseRenderer()


def refused_answer(response: BotAskResponse, code: str, message: str) -> BotAskResponse:
    return _renderer.error_response(
        provider=response.provider, code=code, message=message, thread_id=response.thread_id
    )


async def check_bot_answer(
    session: AsyncSession,
    *,
    organization_id: UUID,
    installation_id: UUID,
    channel_id: str | None,
    response: BotAskResponse,
    request_id: str | None,
) -> tuple[BotAskResponse, Verdict | None]:
    """The response to post: the same, one without personal data, or a refusal. Its source
    list is checked (file names) and never changed."""
    message_id = as_uuid(response.message_id)
    if message_id is None:  # an error reply: fixed words
        return response, None
    answer, heading, sources = response.text, "", ""
    if response.citations:
        answer, heading, sources = response.text.rpartition(SOURCES_HEADING)
    verdict = await check(
        session,
        organization_id,
        bot_send_event(
            installation_id=installation_id,
            channel_id=channel_id,
            chat_session_id=response.chat_session_id,
            message_id=message_id,
        ),
        ready([answer, *(citation.label for citation in response.citations)]),
        point="bot",
        changeable=answer,
        end_reads=True,
        request_id=request_id,
    )
    if verdict is None:
        return response, None
    if verdict.refused:
        return refused_answer(response, verdict.code, verdict.message), verdict
    if verdict.redacted is not None:
        text = f"{verdict.redacted}{heading}{sources}"
        response = response.model_copy(update={"text": text})
    return response, verdict


async def check_share(
    session: AsyncSession,
    *,
    organization_id: UUID,
    shared: SharedContent,
    texts: TextLoader,
    request_id: str | None,
) -> Verdict | None:
    """Before the link exists. The page behind it shows stored text, so nothing can be
    replaced here."""
    return await check(
        session,
        organization_id,
        shared.event(uuid4()),
        texts,
        point="share",
        end_reads=True,
        request_id=request_id,
    )


async def check_webhook(
    session: AsyncSession,
    *,
    organization_id: UUID,
    webhook_id: UUID,
    delivery_id: UUID,
    data: Any,
) -> Verdict | None:
    """Payloads of ids and fixed words, which is all that is sent today, need no check."""
    content = content_of(data)
    if not content:
        return None
    return await check(
        session,
        organization_id,
        webhook_event(webhook_id=webhook_id, delivery_id=delivery_id),
        ready(content),
        point="webhook",
        end_reads=True,
        # The delivery records its own outcome: it may be tried again.
        emit_refusal=False,
    )


async def check_tool_call(
    session: AsyncSession | None,
    *,
    spec: ToolSpec,
    call: ToolCall,
    principal: AuthenticatedPrincipal,
    request_id: str | None,
) -> Verdict | None:
    """The arguments of a tool with side effects, and of every tool of an external MCP server:
    also a search there receives what is in them. The executor records the outcome."""
    from app.domains.agents.schemas import ToolEffectPolicy, ToolResult

    organization_id = as_uuid(principal.organization_id)
    if organization_id is None:
        return None
    reads = spec.effect_policy == ToolEffectPolicy.read_only
    if reads and not is_external(call.tool_name):
        return None
    planned = ToolResult(call_id=call.call_id, tool_name=call.tool_name, success=True)
    event = tool_event(spec, call, planned)
    outside = event.destination_type is DestinationType.mcp_server
    if reads:
        event = event.model_copy(update={"kind": ActivityKind.send})
    return await check(
        session,
        organization_id,
        event,
        ready(leaves(call.arguments)),
        point="external_tool" if outside else "tool",
        delivery=outside,
        # An approval belongs to a stored run. (No tool with side effects is on MCP.)
        can_wait=session is not None,
        emit_refusal=False,
        request_id=request_id,
    )


async def check_chat_answer(
    *,
    organization_id: UUID,
    principal: AuthenticatedPrincipal,
    user_id: UUID | None,
    chat_session_id: UUID | None,
    answer: str,
) -> Verdict | None:
    """An answer shown in Rudix itself, in a session of its own. The chat records the event."""
    event = ActivityEventPayload(
        idempotency_key=f"answer:{uuid4()}",
        occurred_at=datetime.now(UTC),
        surface=surface_of(principal.auth_provider),
        kind=ActivityKind.generate,
        actor_user_id=user_id,
        chat_session_id=chat_session_id,
    )
    return await check(
        None,
        organization_id,
        event,
        ready([answer]),
        point="answer",
        changeable=answer,
        delivery=False,
        emit_refusal=False,
    )
