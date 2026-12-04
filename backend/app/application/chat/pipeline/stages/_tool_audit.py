"""Audit events and metrics for the tool calls of a chat answer (1.3.0, R13-07).

The chat pipeline records which tool capabilities an answer used (``ToolOrchestrationResult``,
F342). Every call that ran, and every call the principal was denied, becomes one audit row
with the same actions as the agent workspace (``agent.tool_call.succeeded``,
``agent.tool_call.failed``, ``agent.tool_call.denied``), written in the answer's transaction,
and one ``rudix_agent_tool_calls_total`` count with surface ``chat``. Chat tools only read, so
no call carries an approval. Metadata holds names, codes, and latency; never the question,
the answer, or document text.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.metrics import record_agent_tool_call
from app.domains.chat.services.tool_orchestrator import ChatToolCallRecord

SURFACE = "chat"
EFFECT = "read_only"
SUCCEEDED = "succeeded"
FAILED = "failed"
DENIED = "denied"


def call_outcome(record: ChatToolCallRecord) -> str | None:
    """``denied``, ``succeeded``, ``failed``, or None for a capability that was not used."""
    if not record.authorized:
        return DENIED
    if not record.executed:
        return None
    return SUCCEEDED if record.succeeded else FAILED


async def audit_chat_tool_calls(
    audit_service: Any,
    db_session: Any,
    *,
    orchestration: Any,
    organization_id: UUID,
    user_id: UUID,
    chat_session_id: UUID,
    request_id: str | None,
) -> int:
    """Write the audit rows and count the calls; returns how many calls were recorded."""
    if orchestration is None or not orchestration.enabled:
        return 0
    recorded = 0
    for record in orchestration.tool_calls:
        outcome = call_outcome(record)
        if outcome is None:
            continue
        recorded += 1
        record_agent_tool_call(record.tool_name, SURFACE, EFFECT, outcome)
        await audit_service.record(
            db_session,
            organization_id=organization_id,
            user_id=user_id,
            action=f"agent.tool_call.{outcome}",
            resource_type="chat_session",
            resource_id=chat_session_id,
            request_id=request_id,
            metadata={
                "tool_name": record.tool_name,
                "surface": SURFACE,
                "effect_policy": EFFECT,
                "outcome": outcome,
                "approval_id": None,
                "latency_ms": record.latency_ms,
                "error_code": record.error_code,
                "denial_reason": record.denial_reason,
                "principal_user_id": str(user_id),
                "principal_org_id": str(organization_id),
            },
        )
    return recorded
