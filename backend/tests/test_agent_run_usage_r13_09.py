"""R13-09: run usage view on the run detail and spec tokens in the admin tool policy."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.core.config import settings
from app.domains.agents.schemas.run_usage import (
    MAX_USAGE_ENTRIES,
    run_usage_from_ledger,
)
from tests import test_agent_runs_api as base
from tests.test_agent_policy_service_cov2 import ORG, _service
from tests.test_agent_runs_api_cov import RUNS, _login, _run

agent_runs_client = base.agent_runs_client

_LEDGER = {
    "entries": [
        {
            "kind": "model",
            "sequence": 1,
            "name": "model",
            "model": "gpt-test",
            "input_tokens": 100,
            "output_tokens": 20,
            "cached_tokens": 40,
            "total_tokens": 120,
            "cost_usd": "0.0012",
            "duration_ms": 300,
            "outcome": "success",
            "stop_reason": "tool_calls",
            "prompt": "never exposed",
        },
        {
            "kind": "tool",
            "sequence": 1,
            "name": "search_documents",
            "total_tokens": 10,
            "cost_usd": "0.0001",
            "duration_ms": 50,
            "outcome": "success",
            "cache_hit": True,
        },
        {"kind": "final", "name": "final_answer", "total_tokens": 5, "cost_usd": "bad"},
        "not-a-dict",
    ]
}


def test_usage_view_totals_and_safe_fields() -> None:
    usage = run_usage_from_ledger(_LEDGER)
    assert usage is not None
    assert [e.kind for e in usage.entries] == ["model", "tool", "final"]
    assert usage.totals.input_tokens == 100
    assert usage.totals.cached_tokens == 40
    assert usage.totals.total_tokens == 135
    assert usage.totals.cost_usd == "0.0013"
    assert (usage.totals.model_calls, usage.totals.tool_steps, usage.totals.cache_hits) == (
        1,
        1,
        1,
    )
    assert "prompt" not in usage.entries[0].model_dump()
    assert usage.entries[2].cost_usd == "0"
    assert usage.truncated is False


@pytest.mark.parametrize("stored", [None, {}, {"entries": []}, {"entries": "x"}, "x"])
def test_usage_view_none_without_entries(stored: object) -> None:
    assert run_usage_from_ledger(stored) is None


def test_usage_view_tolerates_bad_numbers_and_truncates() -> None:
    odd = {"kind": 5, "sequence": "x", "total_tokens": True, "input_tokens": -4, "name": " "}
    entries = [odd] + [{"kind": "tool", "name": "t"}] * MAX_USAGE_ENTRIES
    usage = run_usage_from_ledger({"entries": entries})
    assert usage is not None
    assert len(usage.entries) == MAX_USAGE_ENTRIES
    assert usage.truncated is True
    first = usage.entries[0]
    assert (first.kind, first.sequence, first.total_tokens, first.input_tokens, first.name) == (
        "tool",
        0,
        0,
        0,
        "",
    )


@pytest.mark.asyncio
async def test_run_detail_exposes_usage_org_scoped(agent_runs_client, db_session: AsyncSession):
    user, org, other, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="completed")
    plain = await agent_runs_client.get(f"{RUNS}/{run.id}", headers=headers)
    assert plain.status_code == 200
    assert plain.json()["usage"] is None

    run.usage_ledger_json = _LEDGER
    await db_session.commit()
    body = (await agent_runs_client.get(f"{RUNS}/{run.id}", headers=headers)).json()
    assert body["usage"]["totals"]["cache_hits"] == 1
    assert body["usage"]["entries"][1]["name"] == "search_documents"

    other_user = await base._seed_user_for_org(db_session, organization=other)
    from app.auth.token_codec import create_app_access_token

    token = create_app_access_token(
        subject=other_user.external_auth_id,
        organization_id=str(other.id),
        expires_in_seconds=600,
    )
    foreign = await agent_runs_client.get(
        f"{RUNS}/{run.id}", headers=base._auth_headers(token=token, organization_id=str(other.id))
    )
    assert foreign.status_code == 404


@pytest.mark.asyncio
async def test_cancel_response_carries_usage(agent_runs_client, db_session: AsyncSession):
    user, org, _other, headers = await _login(db_session)
    run = await _run(db_session, user, org, status="running")
    run.usage_ledger_json = _LEDGER
    await db_session.commit()
    resp = await agent_runs_client.post(f"{RUNS}/{run.id}/cancel", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["usage"]["totals"]["total_tokens"] == 135


@pytest.mark.asyncio
async def test_policy_reports_spec_tokens_and_default_budget(monkeypatch) -> None:
    monkeypatch.setattr(settings, "agent_tool_spec_max_tokens", 50)
    service, _ = _service()
    policy = await service.get_policy(object(), organization_id=ORG)  # type: ignore[arg-type]
    by_name = {t.tool_name: t for t in policy.resolved_tools}
    search = by_name["search_documents"]
    assert search.spec_tokens is not None and search.spec_tokens > 0
    assert search.within_spec_budget == (search.spec_tokens <= 50)
    assert any(t.within_spec_budget is False for t in policy.resolved_tools)
    budget = policy.default_run_budget
    assert budget is not None
    assert budget.max_total_tokens == settings.agent_run_max_total_tokens
    assert budget.max_total_cost_usd == float(settings.agent_run_max_cost_usd)
    assert budget.tool_spec_max_tokens == settings.agent_tool_spec_max_tokens
    assert budget.runtime_mode == settings.agent_runtime_mode
    # a tool without a loop input schema reports no spec size
    none_tools = [t for t in policy.resolved_tools if t.spec_tokens is None]
    for tool in none_tools:
        assert tool.within_spec_budget is None
