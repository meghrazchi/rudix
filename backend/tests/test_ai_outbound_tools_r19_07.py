"""Tools with side effects and the outbound guard: approvals bound to content (R19-07)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import activity_sources, gate, outbound_guard
from app.application.ai_security.answer_topics import load_answer_guard
from app.application.ai_security.detached import DetachedEmitter
from app.application.ai_security.outbound_points import check_tool_call
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import (
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolResult,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentToolExecutor, ToolRegistry
from app.domains.agents.services.tool_content_check import covers_content
from app.models.agent import AgentApproval, AgentRun, AgentToolCall
from tests.ai_outbound_support import SSN, add_policy, guard_audit
from tests.ai_security_support import factory_of, make_org, queued_events

pytestmark = pytest.mark.both_dialects
SECRET = {"note": f"The number is {SSN}."}
INSIDE, OUTSIDE = "tickets.create_ticket", "external_mcp.crm.create_note"


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    yield
    gate.forget_all()


@dataclass
class Tools:
    session: AsyncSession
    org_id: UUID
    user_id: UUID
    run_id: UUID
    sent: list[dict[str, Any]] = field(default_factory=list)

    async def call(
        self,
        arguments: dict[str, Any],
        *,
        name: str = INSIDE,
        approval: Any = None,
        effect: ToolEffectPolicy = ToolEffectPolicy.side_effect,
        surface: ToolSurface = ToolSurface.api,
        with_session: bool = True,
        **spec: Any,
    ) -> ToolResult:
        registry = ToolRegistry()

        async def handler(call: ToolCall, principal: Any) -> dict[str, Any]:
            self.sent.append(call.arguments)
            return {"ok": True}

        registry.register_tool(
            spec=ToolSpec(
                name=name,
                description="Writes somewhere, for these tests.",
                capability="tickets.write",
                effect_policy=effect,
                required_roles=["admin"],
                surfaces=[ToolSurface.api, ToolSurface.mcp],
                budget=ToolBudget(max_calls_per_run=20, timeout_ms=5000),
                **spec,
            ),
            handler=handler,
        )
        result = await AgentToolExecutor(registry=registry).execute(
            session=self.session if with_session else None,
            call=ToolCall(
                run_id=str(self.run_id),
                tool_name=name,
                organization_id=str(self.org_id),
                user_id=str(self.user_id),
                arguments=arguments,
                idempotency_key=f"key-{uuid4()}",
                approval_id=str(approval) if approval else None,
                surface=surface,
            ),
            principal=AuthenticatedPrincipal(
                user_id=str(self.user_id),
                organization_id=str(self.org_id),
                email=None,
                roles=["admin"],
                auth_provider="app",
            ),
            request_id="rid",
        )
        await self.session.commit()
        return result

    async def approvals(self) -> list[AgentApproval]:
        rows = await self.session.execute(
            select(AgentApproval)
            .where(AgentApproval.organization_id == self.org_id)
            .order_by(AgentApproval.created_at)
        )
        return list(rows.scalars().all())

    async def decide(self, approval_id: str, status: str = "approved") -> None:
        approval = await self.session.get(AgentApproval, UUID(approval_id))
        assert approval is not None
        approval.status = status
        await self.session.commit()


@pytest.fixture
async def tools(db_session: AsyncSession) -> Tools:
    org, user = await make_org(db_session)
    run = AgentRun(organization_id=org.id, user_id=user.id, status="running", objective="Go")
    db_session.add(run)
    await db_session.commit()
    return Tools(db_session, org.id, user.id, run.id)


def _code(result: ToolResult) -> ToolErrorCode:
    assert result.error is not None and SSN not in result.model_dump_json()
    return ToolErrorCode(result.error.code)


async def test_a_blocked_call_is_not_made(tools: Tools) -> None:
    await add_policy(tools.session, tools.org_id)
    for name in (INSIDE, OUTSIDE):
        result = await tools.call(SECRET, name=name)
        assert _code(result) == "authorization_failed"
        assert result.error is not None and result.error.details["error"] == "content_blocked"
        assert result.error.safe_message == outbound_guard.BLOCKED and not result.error.retryable
    assert tools.sent == []
    inside, outside = await queued_events(tools.session, tools.org_id)
    assert (inside.outcome, inside.output_finding_count) == ("denied", 1)
    assert outside.destination_type == "mcp_server" and outside.destination_id == "crm"
    assert (await tools.session.execute(select(AgentToolCall))).first() is None
    assert (await tools.call({"note": "Fine."})).success and tools.sent == [{"note": "Fine."}]


async def test_reading_inside_rudix_is_not_checked(
    tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*_: Any, **__: Any) -> Any:
        raise AssertionError("checked")

    monkeypatch.setattr(outbound_guard, "load_plan", never)
    result = await tools.call(SECRET, effect=ToolEffectPolicy.read_only)
    assert result.success and await guard_audit(tools.session, tools.org_id) == []


async def test_reading_from_an_external_server_is_checked(tools: Tools) -> None:
    """A search on another system receives what is in its arguments."""
    policy = await add_policy(tools.session, tools.org_id)
    read = {"name": OUTSIDE, "effect": ToolEffectPolicy.read_only}
    refused = await tools.call(SECRET, **read)
    assert _code(refused) is ToolErrorCode.authorization_failed and tools.sent == []
    assert (await tools.call({"query": "opening hours"}, **read)).success
    policy.action = "require_approval"
    await tools.session.commit()
    waiting = await tools.call(SECRET, **read)
    assert _code(waiting) is ToolErrorCode.approval_required
    (approval,) = await tools.approvals()
    await tools.decide(str(approval.id))
    assert (await tools.call(SECRET, **read, approval=approval.id)).success
    events = await queued_events(tools.session, tools.org_id)
    assert [(event.kind, event.outcome, event.output_finding_count) for event in events] == [
        ("send", "denied", 1),
        ("tool_read", "succeeded", 0),
        ("send", "succeeded", 1),
    ]


@pytest.mark.parametrize("arguments", [{"fields": {SSN: "x"}}, [{"rows": [{SSN: None}]}]])
async def test_object_keys_are_content(tools: Tools, arguments: Any) -> None:
    await add_policy(tools.session, tools.org_id)
    values = arguments if isinstance(arguments, dict) else {"items": arguments}
    assert _code(await tools.call(values, name=OUTSIDE)) is ToolErrorCode.authorization_failed


async def test_ids_and_measurements_are_not_personal_data(tools: Tools) -> None:
    await add_policy(tools.session, tools.org_id)
    harmless = {
        "score": 0.4111111111111112,
        "order": 4111111111111112,  # looks like a card, but its check digit is wrong
        "parent": "41111111-1111-4111-8111-411111111111",
    }
    assert (await tools.call(harmless, name=OUTSIDE)).success
    for card in (4111111111111111, 4111111111111111.0, "4111 1111 1111 1111"):
        blocked = await tools.call({"card": card}, name=OUTSIDE)
        assert blocked.error is not None and blocked.error.details["error"] == "content_blocked"


async def test_an_approval_covers_exactly_the_checked_content(tools: Tools) -> None:
    policy = await add_policy(tools.session, tools.org_id, action="require_approval")
    first = await tools.call(SECRET)
    assert _code(first) == "approval_required" and tools.sent == []
    (approval,) = await tools.approvals()
    claim = approval.request_payload_json["content_check"]
    assert claim["policy_ids"] == [str(policy.id)] and claim["finding_count"] == 1
    assert len(claim["digest"]) == 64
    assert await queued_events(tools.session, tools.org_id) == []  # nothing happened yet
    assert _code(await tools.call(SECRET, approval=approval.id)) == "approval_required"
    assert len(await tools.approvals()) == 1  # still waiting for the same one
    await tools.decide(str(approval.id))
    # Other arguments under the same approval ask again; the approved ones run.
    changed = await tools.call({"note": f"Other {SSN}"}, approval=approval.id)
    assert _code(changed) == "approval_required" and tools.sent == []
    assert len(await tools.approvals()) == 2
    assert (await tools.call(SECRET, approval=approval.id)).success
    assert tools.sent == [SECRET]
    (event,) = [e for e in await queued_events(tools.session, tools.org_id)]
    assert (event.outcome, event.output_finding_count) == ("succeeded", 1)


async def test_an_approval_from_before_the_policy_is_not_enough(tools: Tools) -> None:
    waiting = await tools.call(SECRET, approval_required=True)
    assert _code(waiting) == "approval_required"
    (approval,) = await tools.approvals()
    assert "content_check" not in approval.request_payload_json
    await tools.decide(str(approval.id))
    await add_policy(tools.session, tools.org_id, action="require_approval")
    asked = await tools.call(SECRET, approval=approval.id, approval_required=True)
    assert _code(asked) == "approval_required" and tools.sent == []
    # A tool that always needs one is content with it when no policy asks for more.
    clean = await tools.call({"note": "Fine."}, approval=approval.id, approval_required=True)
    assert clean.success


async def test_block_wins_over_an_approval_given_earlier(tools: Tools) -> None:
    policy = await add_policy(tools.session, tools.org_id, action="require_approval")
    await tools.call(SECRET)
    (approval,) = await tools.approvals()
    await tools.decide(str(approval.id))
    policy.action = "block"
    await tools.session.commit()
    result = await tools.call(SECRET, approval=approval.id)
    assert _code(result) == "authorization_failed" and tools.sent == []


@pytest.mark.parametrize(("name", "runs"), [(INSIDE, True), (OUTSIDE, False)])
async def test_a_failed_check(
    tools: Tools, monkeypatch: pytest.MonkeyPatch, name: str, runs: bool
) -> None:
    """D28: only a call that leaves Rudix is held back; both are recorded."""

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    await add_policy(tools.session, tools.org_id)
    monkeypatch.setattr(outbound_guard, "load_plan", broken)
    result = await tools.call(SECRET, name=name)
    assert result.success is runs and bool(tools.sent) is runs
    if not runs:
        assert _code(result) == "tool_unavailable"
        assert result.error is not None and result.error.retryable
    (row,) = await guard_audit(tools.session, tools.org_id)
    assert row.action.endswith("unchecked_allowed" if runs else "unchecked_blocked")
    assert SSN not in json.dumps(row.metadata_json)


async def test_a_call_without_a_stored_run_cannot_wait_for_an_approval(
    tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_policy(tools.session, tools.org_id, action="require_approval")
    factory = factory_of(tools.session)
    emitter = DetachedEmitter(factory)
    monkeypatch.setattr(activity_sources, "detached_emitter", emitter)
    monkeypatch.setitem(outbound_guard.check.__kwdefaults__, "session_factory", factory)
    result = await tools.call(SECRET, with_session=False)
    await emitter.drain()
    assert _code(result) == "authorization_failed" and tools.sent == []
    assert result.error is not None
    assert result.error.details["error"] == "content_needs_approval"
    assert await tools.approvals() == []
    (event,) = await queued_events(tools.session, tools.org_id)
    assert event.outcome == "denied"


@pytest.mark.parametrize("payload", [None, {}, {"content_check": "x"}, {"content_check": {}}])
def test_a_payload_without_a_digest_covers_nothing(payload: Any) -> None:
    call = ToolCall(
        run_id="run", tool_name=INSIDE, organization_id="org", user_id="user", arguments={}
    )
    assert not covers_content(payload, call)


async def test_a_principal_without_a_real_organization_has_no_policies(tools: Tools) -> None:
    principal: Any = SimpleNamespace(organization_id="local", user_id="local")
    nothing: Any = None
    verdict = await check_tool_call(
        tools.session, spec=nothing, call=nothing, principal=principal, request_id=None
    )
    assert verdict is None


async def test_agent_answers_are_not_checked_while_the_guard_is_off(
    tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", False)
    gate.forget_all()
    assert await load_answer_guard(tools.session, tools.org_id, user_id=tools.user_id) is None
