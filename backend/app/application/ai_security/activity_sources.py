"""Turns each kind of action into content-free activity events (R19-02).

One function per exit or action, called by the code that performs it:

- ``emit_chat_activity``: the chat persist stage (prompt, retrieve, generate);
- ``emit_agent_answer``: the final answer of an agent run;
- ``emit_tool_activity``: the agent tool executor (API runs, MCP calls, external MCP tools);
- ``emit_bot_send``: Slack and Teams answers;
- ``emit_share``: answer, chat, and agent trace share links;
- ``emit_webhook_send``: webhook deliveries.

The idempotency key names the source record, so a retry of the same action adds nothing.
Evaluation runs replay questions as a synthetic user and are not recorded.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate
from app.application.ai_security.detached import detached_emitter
from app.application.ai_security.emit import emit
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.ai_security.schemas.activity import (
    MAX_TOPIC_IDS,
    ActivityEventPayload,
    as_uuid,
    bounded_documents,
    safe_identifier,
)
from app.models.ai_activity import (
    ActivityKind,
    ActivityOutcome,
    ActivitySurface,
    AudienceKind,
    DestinationType,
)

if TYPE_CHECKING:
    from app.application.chat.pipeline.context import ChatContext
    from app.domains.agents.schemas import ToolCall, ToolResult, ToolSpec

_EVALUATION_PROVIDER = "evaluation"
# ``AuthenticatedPrincipal.auth_provider`` of a run of an automation (its owner, no session).
_AUTOMATION_PROVIDER = "automation"
_CREDENTIAL_PROVIDERS = frozenset({"api_key", "service_account"})
_EXTERNAL_MCP_PREFIX = "external_mcp."
_DELETE_WORDS = frozenset({"delete", "remove", "purge", "destroy", "drop"})
_DOCUMENT_KEYS = frozenset(
    {"document_id", "document_ids", "source_document_id", "target_document_id"}
)
# A tool output is already bounded in bytes; this bounds the walk over it as well.
_MAX_NODES = 20_000
# The agent package imports this module (the tool executor), so its enums are named by value.
_READ_ONLY, _MCP, _APPROVAL_REQUIRED = "read_only", "mcp", "approval_required"
_DENIED_CODES = frozenset(
    {"authorization_failed", "budget_exceeded", "rate_limit_exceeded", "tool_unavailable"}
)


def surface_of(auth_provider: str) -> ActivitySurface:
    if auth_provider.endswith("_bot"):
        return ActivitySurface.bot
    if auth_provider in _CREDENTIAL_PROVIDERS:
        return ActivitySurface.api
    if auth_provider == _AUTOMATION_PROVIDER:
        return ActivitySurface.automation
    return ActivitySurface.web


async def emit_chat_activity(ctx: ChatContext, session: AsyncSession, *, enabled: bool) -> bool:
    """Prompt, retrieval, and generation of one answered question, in its transaction."""
    request = ctx.request
    gate.remember(request.organization_id, enabled)
    if not enabled or request.principal.auth_provider == _EVALUATION_PROVIDER:
        return False

    def build() -> Sequence[ActivityEventPayload]:
        limit = settings.ai_security_event_max_document_ids
        message_id = ctx.ids.assistant_message_id
        read = bounded_documents(
            [chunk.document_id for chunk in ctx.retrieval.selected_chunks], limit=limit
        )
        cited = bounded_documents(
            [citation.document_id for citation in ctx.generation.citations], limit=limit
        )
        now = datetime.now(UTC)
        guard = ctx.config.topic_guard
        refusal = guard.refusal if guard is not None else None
        return [
            ActivityEventPayload(
                idempotency_key=f"chat:{message_id}:{kind.value}",
                occurred_at=now,
                surface=surface_of(request.principal.auth_provider),
                kind=kind,
                actor_user_id=request.user_id,
                chat_session_id=ctx.ids.chat_session_id,
                chat_message_id=message_id,
                document_ids=documents[0],
                document_count=documents[1],
                restricted_topic_ids=list(refusal.topic_ids) if refusal else [],
                high_confidence_topic_ids=list(refusal.high_confidence_ids) if refusal else [],
            ).with_findings_of(ctx.config.checked_answer if kind is ActivityKind.generate else None)
            for kind, documents in (
                (ActivityKind.prompt, ([], 0)),
                # A cached answer reads nothing new: its citations are what was read.
                (ActivityKind.retrieve, read if read[1] else cited),
                (ActivityKind.generate, cited),
            )
        ]

    return await emit(
        session,
        organization_id=request.organization_id,
        source="chat",
        build=build,
        enabled=True,
    )


def tool_kind(spec: ToolSpec) -> ActivityKind:
    if spec.effect_policy == _READ_ONLY:
        return ActivityKind.tool_read
    words = spec.name.rsplit(".", 1)[-1].split("_")
    return ActivityKind.tool_delete if _DELETE_WORDS & set(words) else ActivityKind.tool_write


def _collect_ids(value: Any, found: list[Any]) -> None:
    """Document ids anywhere in a JSON value, without recursion and with a node limit."""
    stack: list[Any] = [value]
    visited = 0
    while stack and visited < _MAX_NODES:
        node = stack.pop()
        visited += 1
        if isinstance(node, dict):
            for key, item in node.items():
                if key in _DOCUMENT_KEYS:
                    found.extend(item if isinstance(item, list) else [item])
                elif isinstance(item, dict | list):
                    stack.append(item)
        elif isinstance(node, list):
            stack.extend(item for item in node if isinstance(item, dict | list))


def _topics_in(output: Any) -> dict[str, Any]:
    """Restricted topics that made one of Rudix's own tools, or a run, refuse its answer."""
    grounding = output.get("grounding") if isinstance(output, dict) else None
    if not isinstance(grounding, dict):
        return {}
    return {
        name: bounded_documents(grounding.get(name), limit=MAX_TOPIC_IDS)[0]
        for name in ("restricted_topic_ids", "high_confidence_topic_ids")
    }


async def emit_agent_answer(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal: AuthenticatedPrincipal,
    run_id: UUID,
    output: Any,
    citations: Sequence[Any],
) -> bool:
    """The final answer of an agent run, in the transaction that completes it."""
    if principal.auth_provider == _EVALUATION_PROVIDER:
        return False

    def build() -> Sequence[ActivityEventPayload]:
        found: list[Any] = []
        _collect_ids(list(citations), found)
        documents, total = bounded_documents(
            found, limit=settings.ai_security_event_max_document_ids
        )
        return [
            ActivityEventPayload(
                idempotency_key=f"agent:{run_id}:generate",
                occurred_at=datetime.now(UTC),
                surface=surface_of(principal.auth_provider),
                kind=ActivityKind.generate,
                actor_user_id=as_uuid(principal.user_id),
                agent_run_id=run_id,
                document_ids=documents,
                document_count=total,
                **_topics_in(output),
            )
        ]

    return await emit(session, organization_id=organization_id, source="agent_tool", build=build)


def is_external(tool_name: str) -> bool:
    """A tool that runs on another system's MCP server."""
    return tool_name.startswith(_EXTERNAL_MCP_PREFIX)


def tool_event(spec: ToolSpec, call: ToolCall, result: ToolResult) -> ActivityEventPayload:
    found: list[Any] = []
    _collect_ids(call.arguments, found)
    _collect_ids(result.output, found)
    documents, total = bounded_documents(found, limit=settings.ai_security_event_max_document_ids)
    outcome = ActivityOutcome.succeeded
    if not result.success:
        denied = result.error is not None and result.error.code in _DENIED_CODES
        outcome = ActivityOutcome.denied if denied else ActivityOutcome.failed
    external = is_external(call.tool_name)
    server = call.tool_name.split(".")[1] if external else None
    on_mcp = call.surface == _MCP
    return ActivityEventPayload(
        idempotency_key=safe_identifier(f"tool:{call.run_id}:{call.call_id}", max_length=128),
        occurred_at=datetime.now(UTC),
        surface=ActivitySurface.mcp if on_mcp else ActivitySurface.api,
        kind=tool_kind(spec),
        outcome=outcome,
        actor_user_id=as_uuid(call.user_id),
        # An MCP call gets a random run id that names no stored run.
        agent_run_id=None if on_mcp else as_uuid(call.run_id),
        tool_name=call.tool_name,
        destination_type=DestinationType.mcp_server if server else None,
        destination_id=safe_identifier(server, max_length=255) if server else None,
        audience_kind=AudienceKind.external if server else None,
        document_ids=documents,
        document_count=total,
        # What an external server returns is not trusted to name topics.
        **({} if external else _topics_in(result.output)),
    )


async def emit_tool_activity(
    session: AsyncSession | None,
    *,
    spec: ToolSpec,
    call: ToolCall,
    result: ToolResult,
    principal: AuthenticatedPrincipal,
    checked: ActivityEventPayload | None = None,
) -> bool:
    """One tool call. A call that waits for approval did nothing yet and is not recorded.

    The event belongs to the principal's organization, never to one a call merely names.
    ``checked``: what the outbound guard found in the arguments. A read of an external server
    that took sensitive content there, or was refused for it, is recorded as sent content.
    """
    organization_id = as_uuid(principal.organization_id)
    if organization_id is None or principal.auth_provider == _EVALUATION_PROVIDER:
        return False
    if result.error is not None and result.error.code == _APPROVAL_REQUIRED:
        return False

    def build() -> ActivityEventPayload:
        event = tool_event(spec, call, result).with_findings_of(checked)
        if checked is not None and (
            event.outcome is ActivityOutcome.denied
            or event.output_finding_count
            or event.restricted_topic_ids
        ):
            return event.model_copy(update={"kind": checked.kind})
        return event

    if session is None:
        return detached_emitter.submit(organization_id, build)
    return await emit(
        session, organization_id=organization_id, source="agent_tool", build=lambda: [build()]
    )


def bot_send_event(
    *,
    installation_id: UUID,
    channel_id: str | None,
    chat_session_id: str | None,
    message_id: UUID,
    delivered: bool = True,
) -> ActivityEventPayload:
    return ActivityEventPayload(
        idempotency_key=f"bot:{installation_id}:{message_id}",
        occurred_at=datetime.now(UTC),
        surface=ActivitySurface.bot,
        kind=ActivityKind.send,
        outcome=ActivityOutcome.succeeded if delivered else ActivityOutcome.failed,
        chat_session_id=as_uuid(chat_session_id),
        chat_message_id=message_id,
        destination_type=DestinationType.bot_channel,
        destination_id=safe_identifier(
            f"{installation_id}:{channel_id or 'direct'}", max_length=255
        ),
        audience_kind=AudienceKind.channel,
    )


async def emit_bot_send(
    session: AsyncSession,
    *,
    organization_id: UUID,
    installation_id: UUID,
    channel_id: str | None,
    chat_session_id: str | None,
    chat_message_id: str | None,
    delivered: bool,
    checked: ActivityEventPayload | None = None,
) -> bool:
    """An answer posted to a channel. Error replies carry no message id and no content."""
    message_id = as_uuid(chat_message_id)
    if message_id is None:
        return False
    return await emit(
        session,
        organization_id=organization_id,
        source="bot",
        build=lambda: [
            bot_send_event(
                installation_id=installation_id,
                channel_id=channel_id,
                chat_session_id=chat_session_id,
                message_id=message_id,
                delivered=delivered,
            ).with_findings_of(checked)
        ],
    )


@dataclass(frozen=True)
class SharedContent:
    """What a share link opens, and for whom. ``audience_size`` is set for named people."""

    actor_user_id: UUID
    auth_provider: str
    destination: DestinationType
    audience: AudienceKind
    audience_size: int | None = None
    chat_message_id: UUID | None = None
    chat_session_id: UUID | None = None
    agent_run_id: UUID | None = None

    def event(self, share_id: UUID) -> ActivityEventPayload:
        """The destination is the share's id; its token is a secret."""
        return ActivityEventPayload(
            idempotency_key=f"share:{self.destination.value}:{share_id}",
            occurred_at=datetime.now(UTC),
            surface=surface_of(self.auth_provider),
            kind=ActivityKind.share,
            actor_user_id=self.actor_user_id,
            agent_run_id=self.agent_run_id,
            chat_session_id=self.chat_session_id,
            chat_message_id=self.chat_message_id,
            destination_type=self.destination,
            destination_id=str(share_id),
            audience_kind=self.audience,
            audience_size=self.audience_size,
        )


async def emit_share(
    session: AsyncSession,
    *,
    organization_id: UUID,
    share_id: UUID,
    shared: SharedContent,
    checked: ActivityEventPayload | None = None,
) -> bool:
    """A new share link."""
    return await emit(
        session,
        organization_id=organization_id,
        source="share",
        build=lambda: [shared.event(share_id).with_findings_of(checked)],
    )


def webhook_event(
    *,
    webhook_id: UUID,
    delivery_id: UUID,
    actor_user_id: UUID | None = None,
    delivered: bool = True,
    denied: bool = False,
) -> ActivityEventPayload:
    failure = ActivityOutcome.denied if denied else ActivityOutcome.failed
    return ActivityEventPayload(
        idempotency_key=f"webhook:{delivery_id}",
        occurred_at=datetime.now(UTC),
        surface=ActivitySurface.api,
        kind=ActivityKind.send,
        outcome=ActivityOutcome.succeeded if delivered else failure,
        actor_user_id=actor_user_id,
        destination_type=DestinationType.webhook,
        destination_id=str(webhook_id),
        audience_kind=AudienceKind.external,
    )


async def emit_webhook_send(
    session: AsyncSession,
    *,
    organization_id: UUID,
    webhook_id: UUID,
    delivery_id: UUID,
    actor_user_id: UUID | None,
    delivered: bool,
    checked: ActivityEventPayload | None = None,
    denied: bool = False,
) -> bool:
    """``denied``: the outbound guard kept the delivery back."""
    return await emit(
        session,
        organization_id=organization_id,
        source="webhook",
        build=lambda: [
            webhook_event(
                webhook_id=webhook_id,
                delivery_id=delivery_id,
                actor_user_id=actor_user_id,
                delivered=delivered,
                denied=denied,
            ).with_findings_of(checked)
        ],
    )
