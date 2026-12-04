"""GET /admin/usage/stage-costs and PATCH /admin/quotas/policy ``stage_limits`` (R09-09)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_b2_support import install_fake_redis
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_quotas_f154 import (  # noqa: F401  (pytest fixtures re-exported)
    _auth,
    admin_ctx,
    member_ctx,
    owner_ctx,
    quota_client,
)

from app.domains.admin.services import usage_stage_costs
from app.domains.admin.services.usage_stage_costs import (
    InvalidDateRangeError,
    get_stage_costs,
    resolve_window,
)
from app.domains.quota.services.quota_service import get_stage_limits_cached
from app.models.usage import UsageEvent

pytestmark = [pytest.mark.both_dialects]

URL = "/api/v1/admin/usage/stage-costs"
POLICY_URL = "/api/v1/admin/quotas/policy"
# One fixed instant for the whole module: the service's "today" and the seeded events
# both use it, so a run that crosses midnight UTC cannot shift the window.
TODAY = datetime.now(UTC).date()
NOW = datetime.combine(TODAY, time(12), tzinfo=UTC)


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> _FrozenDateTime:  # type: ignore[override]
        return cls.fromtimestamp(NOW.timestamp(), tz)


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usage_stage_costs, "datetime", _FrozenDateTime)


def _event(
    org_id: str,
    event_type: str,
    *,
    cost: str | None,
    metadata: dict[str, Any],
    days_ago: int = 0,
) -> UsageEvent:
    return UsageEvent(
        organization_id=UUID(org_id),
        event_type=event_type,
        cost_usd=Decimal(cost) if cost is not None else None,
        metadata_json=metadata,
        created_at=NOW - timedelta(days=days_ago),
    )


def _stage(prompt: int, completion: int, cost: float | None, estimated: bool = False) -> dict:
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cost_usd": cost,
        "estimated": estimated,
    }


async def _seed_usage(db_session: AsyncSession, org_id: str) -> None:
    db_session.add_all(
        [
            # 0.9.0 completed run: stage_costs and plan key.
            _event(
                org_id,
                "chat.completion",
                cost="0.030000",
                metadata={
                    "plan_key": "business",
                    "stage_costs": {
                        "retrieve": {**_stage(7, 0, None), "calls": 0},
                        "generate": {
                            **_stage(100, 20, 0.02),
                            "cached_tokens": 64,
                            "cache_write_tokens": 30,
                            "calls": 2,
                        },
                        "verifier": _stage(50, 10, 0.01),
                    },
                    # Also present: must not be counted twice.
                    "token_ledger": [{"stage": "generate", "prompt_tokens": 100}],
                },
            ),
            # 0.5.0 to 0.8.0 completed run: the per-call ledger list, no plan key.
            _event(
                org_id,
                "chat.completion",
                cost="0.010000",
                metadata={
                    "token_ledger": [
                        {
                            "stage": "generate",
                            "prompt_tokens": 40,
                            "completion_tokens": 5,
                            "cost_usd": 0.006,
                            "estimated": True,
                        },
                        {
                            "stage": "rerank",
                            "prompt_tokens": 30,
                            "completion_tokens": 2,
                            "cost_usd": 0.004,
                            "estimated": False,
                        },
                        "junk",
                    ]
                },
                days_ago=3,
            ),
            # Older completed run: counted, no breakdown.
            _event(org_id, "chat.completion", cost=None, metadata={}, days_ago=5),
            # Cancelled run: per-stage mapping with cost_usd (0.9.0).
            _event(
                org_id,
                "chat.completion.cancelled",
                cost="0.002000",
                metadata={
                    "plan_key": "business",
                    "token_ledger": {
                        "generate": _stage(10, 3, 0.002, True),
                        "Bad Stage!": _stage(1, 1, None),
                    },
                },
            ),
            # Ignored: other event types and outside the window.
            _event(org_id, "document.indexed", cost="9.000000", metadata={}),
            _event(org_id, "chat.completion", cost="5.000000", metadata={}, days_ago=40),
        ]
    )
    await db_session.commit()


async def test_owner_reads_totals_per_stage_and_plan(
    quota_client: AsyncClient,  # noqa: F811
    owner_ctx: dict,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await _seed_usage(db_session, owner_ctx["org_id"])
    resp = await quota_client.get(URL, headers=_auth(owner_ctx["token"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["organization_id"] == owner_ctx["org_id"]
    assert body["from_date"] == str(TODAY - timedelta(days=29))
    assert body["to_date"] == str(TODAY)
    assert body["question_count"] == 3
    assert body["cancelled_count"] == 1
    assert body["unrecorded_breakdown_count"] == 1
    assert body["total_cost_usd"] == pytest.approx(0.042)
    assert body["cost_per_question_usd"] == pytest.approx(0.014)
    stages = {row["stage"]: row for row in body["stages"]}
    assert set(stages) == {"generate", "verifier", "rerank", "retrieve", "other"}
    assert stages["generate"]["prompt_tokens"] == 150
    assert stages["generate"]["completion_tokens"] == 28
    assert stages["generate"]["cost_usd"] == pytest.approx(0.028)
    assert stages["generate"]["estimated"] is True
    assert stages["generate"]["run_count"] == 3
    # R12-01: cached tokens and calls (runs before the field count one call per entry).
    assert stages["generate"]["cached_tokens"] == 64
    assert stages["generate"]["call_count"] == 4
    assert stages["verifier"]["cached_tokens"] == 0
    # R12-04: prompt tokens written to the provider cache; absent before counts as 0.
    assert stages["generate"]["cache_write_tokens"] == 30
    assert stages["verifier"]["cache_write_tokens"] == 0
    assert stages["verifier"]["call_count"] == 1
    assert stages["retrieve"]["cost_usd"] is None
    assert stages["retrieve"]["call_count"] == 0  # explicit calls: 0 stays 0
    assert stages["other"]["prompt_tokens"] == 1
    assert body["stages"][0]["stage"] == "generate"  # most expensive first
    plans = {row["plan_key"]: row for row in body["plans"]}
    assert plans["business"]["question_count"] == 1
    assert plans["business"]["cancelled_count"] == 1
    assert plans["business"]["cost_usd"] == pytest.approx(0.032)
    assert plans["business"]["cost_per_question_usd"] == pytest.approx(0.032)
    assert plans["unrecorded"]["question_count"] == 2
    assert plans["unrecorded"]["cost_per_question_usd"] == pytest.approx(0.005)


async def test_admin_reads_and_member_is_forbidden(
    quota_client: AsyncClient,  # noqa: F811
    admin_ctx: dict,  # noqa: F811
    member_ctx: dict,  # noqa: F811
) -> None:
    resp = await quota_client.get(URL, headers=_auth(admin_ctx["token"]))
    assert resp.status_code == 200
    assert resp.json()["question_count"] == 0
    assert resp.json()["total_cost_usd"] is None
    assert resp.json()["cost_per_question_usd"] is None
    resp = await quota_client.get(URL, headers=_auth(member_ctx["token"]))
    assert resp.status_code == 403


async def test_other_organisations_are_not_counted(
    quota_client: AsyncClient,  # noqa: F811
    owner_ctx: dict,  # noqa: F811
    admin_ctx: dict,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await _seed_usage(db_session, owner_ctx["org_id"])
    resp = await quota_client.get(URL, headers=_auth(admin_ctx["token"]))
    assert resp.status_code == 200
    body = resp.json()
    assert body["organization_id"] == admin_ctx["org_id"]
    assert body["question_count"] == 0 and body["stages"] == [] and body["plans"] == []


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"from": str(TODAY), "to": str(TODAY - timedelta(days=1))}, 422),
        ({"from": str(TODAY - timedelta(days=90)), "to": str(TODAY)}, 422),
        ({"from": str(TODAY - timedelta(days=89)), "to": str(TODAY)}, 200),
        ({"from": "not-a-date"}, 422),
    ],
)
async def test_date_bounds(
    quota_client: AsyncClient,  # noqa: F811
    owner_ctx: dict,  # noqa: F811
    params: dict[str, str],
    expected: int,
) -> None:
    resp = await quota_client.get(URL, params=params, headers=_auth(owner_ctx["token"]))
    assert resp.status_code == expected, resp.text
    if expected == 422 and params.get("from") != "not-a-date":
        assert resp.json()["error"]["code"] == "invalid_date_range"


async def test_window_filters_by_day(db_session: AsyncSession, owner_ctx: dict) -> None:  # noqa: F811
    await _seed_usage(db_session, owner_ctx["org_id"])
    org_id = UUID(owner_ctx["org_id"])
    recent = await get_stage_costs(
        db_session, organization_id=org_id, from_date=TODAY, to_date=TODAY
    )
    assert recent.question_count == 1 and recent.cancelled_count == 1
    old = await get_stage_costs(
        db_session,
        organization_id=org_id,
        from_date=TODAY - timedelta(days=45),
        to_date=TODAY - timedelta(days=35),
    )
    assert old.question_count == 1 and old.unrecorded_breakdown_count == 1
    assert old.total_cost_usd == pytest.approx(5.0)


def test_resolve_window() -> None:
    today = date(2026, 11, 28)
    assert resolve_window(None, None, today=today) == (date(2026, 10, 30), today)
    assert resolve_window(date(2026, 11, 1), None, today=today) == (date(2026, 11, 1), today)
    with pytest.raises(InvalidDateRangeError):
        resolve_window(date(2026, 8, 30), today, today=today)


# ---------------------------------------------------------------------------
# PATCH /admin/quotas/policy stage_limits
# ---------------------------------------------------------------------------


async def test_policy_stage_limits_set_keep_and_clear(
    quota_client: AsyncClient,  # noqa: F811
    owner_ctx: dict,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    headers = _auth(owner_ctx["token"])
    org_id = UUID(owner_ctx["org_id"])
    assert await get_stage_limits_cached(db_session, organization_id=org_id) is None

    resp = await quota_client.patch(
        POLICY_URL, json={"stage_limits": {"rerank": False, "graph_rag": True}}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["stage_limits"] == {"rerank": False, "graph_rag": True}
    # The cached value follows the write (the policy write bumps the org cache version).
    assert await get_stage_limits_cached(db_session, organization_id=org_id) == {
        "rerank": False,
        "graph_rag": True,
    }

    # Omitted: kept. Limits still merge as before.
    resp = await quota_client.patch(
        POLICY_URL,
        json={"questions": {"soft_limit": 1, "hard_limit": 2, "reset_window": "per_day"}},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["stage_limits"] == {"rerank": False, "graph_rag": True}
    assert resp.json()["limits"]["questions"]["hard_limit"] == 2

    # null: every stage allowed.
    resp = await quota_client.patch(POLICY_URL, json={"stage_limits": None}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["stage_limits"] is None
    assert await get_stage_limits_cached(db_session, organization_id=org_id) is None
    get = await quota_client.get(POLICY_URL, headers=headers)
    assert get.json()["stage_limits"] is None

    log = await quota_client.get("/api/v1/admin/quotas/change-log", headers=headers)
    snapshots = [entry["policy_snapshot"] for entry in log.json()["items"]]
    assert {"rerank": False, "graph_rag": True} in [s.get("stage_limits") for s in snapshots]


async def test_policy_stage_limits_validation(
    quota_client: AsyncClient,  # noqa: F811
    admin_ctx: dict,  # noqa: F811
    member_ctx: dict,  # noqa: F811
) -> None:
    headers = _auth(admin_ctx["token"])
    resp = await quota_client.patch(
        POLICY_URL, json={"stage_limits": {"rerank": False, "teleport": False}}, headers=headers
    )
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "unknown_stage"
    assert error["details"]["unknown_stages"] == ["teleport"]
    assert "rerank" in error["details"]["allowed_stages"]
    resp = await quota_client.patch(
        POLICY_URL, json={"stage_limits": {"rerank": "no"}}, headers=headers
    )
    assert resp.status_code == 422
    # Nothing was written.
    assert (await quota_client.get(POLICY_URL, headers=headers)).status_code == 404
    resp = await quota_client.patch(
        POLICY_URL, json={"stage_limits": {"rerank": False}}, headers=_auth(member_ctx["token"])
    )
    assert resp.status_code == 403


async def test_stage_limits_cache_without_policy(db_session: AsyncSession) -> None:
    assert await get_stage_limits_cached(db_session, organization_id=uuid4()) is None
