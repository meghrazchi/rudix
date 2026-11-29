"""Coverage round 2 for AgentPolicyService using in-memory repository fakes."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.agents.schemas.agent_policy import (
    OrgBudgetPolicySummary,
    ToolPolicyUpsertRequest,
)
from app.domains.agents.services import policy_service as ps
from app.domains.agents.services.policy_service import AgentPolicyService

ORG = uuid4()
USER = uuid4()
NOW = datetime(2026, 1, 2, tzinfo=UTC)


def _override(tool_name: str = "search_documents", **fields: Any) -> Any:
    data: dict[str, Any] = {
        "tool_name": tool_name,
        "enabled": True,
        "approval_required": None,
        "required_roles_json": None,
        "max_calls_per_run": None,
        "max_input_bytes": None,
        "max_output_bytes": None,
        "timeout_ms": None,
        "max_retry_attempts": None,
        "updated_at": NOW,
        "updated_by_user_id": None,
    }
    data.update(fields)
    return SimpleNamespace(**data)


class _PolicyRepo:
    def __init__(self, overrides: list[Any] | None = None) -> None:
        self.overrides = overrides or []
        self.upsert_kwargs: dict[str, Any] = {}
        self.deleted: tuple[Any, ...] = ()

    async def list_by_organization(self, session: Any, **_: Any) -> list[Any]:
        return self.overrides

    async def upsert(self, session: Any, **kwargs: Any) -> Any:
        self.upsert_kwargs = kwargs
        return _override(
            kwargs["tool_name"],
            enabled=kwargs["enabled"],
            max_calls_per_run=kwargs["max_calls_per_run"],
            updated_by_user_id=kwargs["updated_by_user_id"],
        )

    async def delete_by_tool(self, session: Any, **kwargs: Any) -> bool:
        self.deleted = (kwargs["organization_id"], kwargs["tool_name"])
        return True


class _GovernanceRepo:
    def __init__(self, governance: Any = None) -> None:
        self.governance = governance

    async def get_by_organization(self, session: Any, **_: Any) -> Any:
        return self.governance


def _service(
    overrides: list[Any] | None = None, governance: Any = None
) -> tuple[AgentPolicyService, _PolicyRepo]:
    repo = _PolicyRepo(overrides)
    service = AgentPolicyService(
        tool_policy_repository=repo,  # type: ignore[arg-type]
        governance_repository=_GovernanceRepo(governance),  # type: ignore[arg-type]
    )
    return service, repo


def _governance() -> Any:
    return SimpleNamespace(
        max_steps=5,
        max_tool_calls_per_run=6,
        max_tool_timeout_ms=7000,
        max_tool_input_bytes=800,
        max_tool_output_bytes=900,
        max_tool_retry_attempts=2,
        max_total_tokens=1000,
        max_total_cost_usd=Decimal("1.5"),
    )


async def test_get_policy_without_overrides_has_no_timestamp() -> None:
    service, _ = _service()
    policy = await service.get_policy(object(), organization_id=ORG)  # type: ignore[arg-type]
    assert policy.policy_updated_at is None
    assert policy.tool_overrides == []
    assert policy.org_budget == OrgBudgetPolicySummary()
    assert [t.tool_name for t in policy.resolved_tools] == sorted(
        t.tool_name for t in policy.resolved_tools
    )


async def test_get_policy_reports_latest_override_and_governance_budget() -> None:
    older = _override("search_documents", updated_at=datetime(2025, 1, 1, tzinfo=UTC))
    newer = _override(
        "documents.list",
        updated_at=NOW,
        updated_by_user_id=USER,
        enabled=False,
        max_calls_per_run=3,
    )
    undated = _override("documents.get", updated_at=None)
    service, _ = _service([older, newer, undated], _governance())
    policy = await service.get_policy(object(), organization_id=ORG)  # type: ignore[arg-type]
    assert policy.policy_updated_at == NOW
    assert policy.org_budget.max_total_cost_usd == 1.5
    assert policy.org_budget.max_steps == 5
    by_name = {t.tool_name: t for t in policy.resolved_tools}
    assert by_name["documents.list"].enabled is False
    assert by_name["documents.list"].max_calls_per_run == 3
    assert by_name["documents.list"].is_overridden is True
    assert by_name["documents.get"].is_overridden is True
    override_by_name = {o.tool_name: o for o in policy.tool_overrides}
    assert override_by_name["documents.list"].updated_by_user_id == str(USER)
    assert override_by_name["search_documents"].updated_by_user_id is None


async def test_effective_policy_for_run_parses_snapshot_timestamp() -> None:
    service, _ = _service(governance=_governance())
    run = SimpleNamespace(id=uuid4(), policy_snapshot_json={"recorded_at": NOW.isoformat()})
    effective = await service.get_effective_policy_for_run(
        object(),  # type: ignore[arg-type]
        organization_id=ORG,
        run=run,  # type: ignore[arg-type]
    )
    assert effective.snapshot_recorded_at == NOW
    assert effective.snapshot == {"recorded_at": NOW.isoformat()}
    assert effective.org_budget.max_tool_calls_per_run == 6

    bad = SimpleNamespace(id=uuid4(), policy_snapshot_json={"recorded_at": "not-a-date"})
    effective = await service.get_effective_policy_for_run(
        object(),  # type: ignore[arg-type]
        organization_id=ORG,
        run=bad,  # type: ignore[arg-type]
    )
    assert effective.snapshot_recorded_at is None

    empty = SimpleNamespace(id=uuid4(), policy_snapshot_json=None)
    effective = await service.get_effective_policy_for_run(
        object(),  # type: ignore[arg-type]
        organization_id=ORG,
        run=empty,  # type: ignore[arg-type]
    )
    assert effective.snapshot is None
    assert effective.snapshot_recorded_at is None


async def test_upsert_and_delete_tool_override() -> None:
    service, repo = _service()
    with pytest.raises(ValueError, match="Unknown tool"):
        await service.upsert_tool_override(
            object(),  # type: ignore[arg-type]
            organization_id=ORG,
            tool_name="ghost",
            updated_by_user_id=USER,
            request=ToolPolicyUpsertRequest(enabled=False),
        )
    response = await service.upsert_tool_override(
        object(),  # type: ignore[arg-type]
        organization_id=ORG,
        tool_name="search_documents",
        updated_by_user_id=USER,
        request=ToolPolicyUpsertRequest(enabled=False, max_calls_per_run=4),
    )
    assert response.organization_id == str(ORG)
    assert response.override.enabled is False
    assert response.override.max_calls_per_run == 4
    assert response.audit_recorded is False
    assert repo.upsert_kwargs["updated_by_user_id"] == USER

    assert (
        await service.delete_tool_override(
            object(),  # type: ignore[arg-type]
            organization_id=ORG,
            tool_name="search_documents",
        )
        is True
    )
    assert repo.deleted == (ORG, "search_documents")


def _run(**fields: Any) -> Any:
    data: dict[str, Any] = {"budget_json": None, "costs_json": None, "max_steps": None}
    data.update(fields)
    return SimpleNamespace(**data)


def test_is_run_over_budget_each_limit() -> None:
    service, _ = _service()
    none = {"org_max_steps": None, "org_max_tool_calls": None, "org_max_total_cost_usd": None}

    assert service.is_run_over_budget(_run(), **none) == (False, "")

    exceeded, reason = service.is_run_over_budget(
        _run(costs_json={"steps_taken": 3}, max_steps=5),
        **{**none, "org_max_steps": 3},
    )
    assert exceeded is True
    assert "steps_taken=3 >= max_steps=3" in reason

    exceeded, reason = service.is_run_over_budget(
        _run(budget_json={"max_tool_calls": 9}, costs_json={"tool_calls_made": 2}),
        **{**none, "org_max_tool_calls": 2},
    )
    assert exceeded is True
    assert "tool_calls_made=2 >= max_tool_calls=2" in reason

    exceeded, reason = service.is_run_over_budget(
        _run(budget_json={"max_total_cost_usd": "0.5"}, costs_json={"total_cost_usd": "0.75"}),
        **none,
    )
    assert exceeded is True
    assert "max_total_cost_usd=0.5" in reason

    exceeded, reason = service.is_run_over_budget(
        _run(budget_json={"max_total_cost_usd": "9"}, costs_json={"total_cost_usd": "1"}),
        **{**none, "org_max_total_cost_usd": Decimal("1")},
    )
    assert exceeded is True
    assert "max_total_cost_usd=1" in reason


def test_is_run_over_budget_tolerates_malformed_numbers() -> None:
    service, _ = _service()
    ok, reason = service.is_run_over_budget(
        _run(
            budget_json={"max_total_cost_usd": "not-a-number"},
            costs_json={"total_cost_usd": "garbage"},
        ),
        org_max_steps=None,
        org_max_tool_calls=None,
        org_max_total_cost_usd=None,
    )
    assert (ok, reason) == (False, "")


def test_build_policy_snapshot_contains_budget_and_tools() -> None:
    service, _ = _service()
    states = [service._resolve_tool_state(spec, None) for spec in service._tool_specs[:2]]
    snapshot = service.build_policy_snapshot(
        org_budget=OrgBudgetPolicySummary(max_steps=2), resolved_tools=states
    )
    assert snapshot["org_budget"]["max_steps"] == 2
    assert [t["tool_name"] for t in snapshot["resolved_tools"]] == [s.tool_name for s in states]
    assert datetime.fromisoformat(snapshot["recorded_at"]).tzinfo is not None


def test_resolve_tool_state_merges_every_override_field() -> None:
    service, _ = _service()
    spec = service._spec_by_name["search_documents"]
    override = _override(
        approval_required=True,
        required_roles_json=["owner"],
        max_calls_per_run=1,
        max_input_bytes=2,
        max_output_bytes=3,
        timeout_ms=4,
        max_retry_attempts=5,
    )
    state = service._resolve_tool_state(spec, override)
    assert state.approval_required is True
    assert state.required_roles == ["owner"]
    assert (state.max_calls_per_run, state.max_input_bytes, state.max_output_bytes) == (1, 2, 3)
    assert (state.timeout_ms, state.max_retry_attempts) == (4, 5)


def test_min_helpers() -> None:
    assert ps._min_non_none(None, None) is None
    assert ps._min_non_none(None, 4) == 4
    assert ps._min_non_none(3, None) == 3
    assert ps._min_non_none(3, 4) == 3
    assert ps._decimal_min_non_none(None, None) is None
    assert ps._decimal_min_non_none(None, Decimal(4)) == Decimal(4)
    assert ps._decimal_min_non_none(Decimal(3), None) == Decimal(3)
    assert ps._decimal_min_non_none(Decimal(3), Decimal(4)) == Decimal(3)
    assert ps._budget_from_governance(None) == OrgBudgetPolicySummary()
    no_cost = SimpleNamespace(**{**vars(_governance()), "max_total_cost_usd": None})
    assert ps._budget_from_governance(no_cost).max_total_cost_usd is None
