"""An imported issue must not blind the engine of its new organization (1.9.0, R19-04)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import detection, dispatch
from app.application.ai_security.emit import enqueue_events
from app.domains.portability.registry import get_entry
from app.domains.portability.services.apply.ids import IdMapper
from app.domains.portability.services.apply.transform import TableTransformer, TransformContext
from app.models.ai_security import AiSecurityIssue
from tests.ai_security_support import activity, factory_of, make_org

pytestmark = pytest.mark.both_dialects


def _import(rows: list[dict[str, Any]], org_id: UUID, user_id: UUID) -> Any:
    ids = IdMapper("preserve", org_id, {})
    context = TransformContext(
        new_org=org_id,
        ids=ids,
        fallback_user=user_id,
        bucket="b",
        remapped_tables=frozenset({"ai_security_issues", "ai_security_policies"}),
    )
    entry = get_entry("ai_security_issues")
    return TableTransformer(AiSecurityIssue.__table__, entry, context).transform(rows)  # type: ignore[arg-type]


@pytest.mark.isolation
async def test_an_imported_closed_issue_does_not_suppress_detection(
    db_session: AsyncSession,
) -> None:
    org, user = await make_org(db_session)
    org_id, user_id = org.id, user.id
    rows = await detection.organization_policies(db_session, detection._policies, org_id)
    policy_id = next(row.id for row in rows if row.detector == "mass_destructive_writes")
    now = datetime.now(UTC)
    exported = {
        "id": str(uuid4()),
        "organization_id": str(uuid4()),
        "policy_id": policy_id,
        "policy_version": 1,
        "detector": "mass_destructive_writes",
        "threat_type": "mass_destructive_writes",
        "severity": "high",
        "severity_is_manual": False,
        "status": "resolved",
        "title": "t",
        "first_seen_at": now,
        "last_seen_at": now,
        "event_count": 1,
        "resource_count": 0,
        "out_of_scope_resource_count": 0,
        "resource_ids": [],
        "out_of_scope_resource_ids": [],
        "created_at": now,
        "updated_at": now,
        # An archive does not hold these; one that does anyway must not get them in.
        "correlation_key": f"actor:{user_id}",
        "last_event_sequence": 5000,
        "agent_run_id": str(uuid4()),
        "chat_session_id": str(uuid4()),
    }
    entry = get_entry("ai_security_issues")
    omitted = {"correlation_key", "last_event_sequence", "agent_run_id", "chat_session_id"}
    assert all(entry.rule_for(name).kind in {"drop", "reissue"} for name in omitted)
    (row,) = _import([exported], org_id, user_id).rows
    row["id"], row["policy_id"] = uuid4(), policy_id
    await db_session.execute(insert(AiSecurityIssue), [row])
    delete = {"kind": "tool_delete", "tool_name": "documents.delete", "actor_user_id": user_id}
    for number in range(21):
        await enqueue_events(db_session, org_id, [activity(f"d:{number}", **delete)])
    await db_session.commit()
    await dispatch.process_organization(org_id, session_factory=factory_of(db_session))
    stmt = select(AiSecurityIssue).where(AiSecurityIssue.organization_id == org_id)
    found = {issue.status: issue for issue in (await db_session.execute(stmt)).scalars().all()}
    assert set(found) == {"resolved", "open"}
    assert found["resolved"].last_event_sequence == 0
    assert str(user_id) not in found["resolved"].correlation_key
