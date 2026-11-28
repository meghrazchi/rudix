"""``scripts/billing_plans.py`` and catalogue validation (0.9.0, B1, R09-03)."""

from __future__ import annotations

import importlib.util
import io
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.billing.services import plan_catalog
from app.domains.billing.services.plan_catalog import PlanDefinition
from app.models.billing import BillingPlan

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND / "scripts" / "billing_plans.py"
EXAMPLE = BACKEND / "scripts" / "billing_plans.example.json"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("script_billing_plans", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _cli(db_session: AsyncSession, *argv: str) -> tuple[int, dict[str, Any]]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    out = io.StringIO()
    code = await _load().run(list(argv), out=out, session_factory=factory)
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


@pytest.mark.asyncio
async def test_import_list_export_round_trip(db_session: AsyncSession, tmp_path: Path) -> None:
    code, result = await _cli(db_session, "import", "--file", str(EXAMPLE))
    assert code == 0 and result == {"imported": ["free", "team", "business"]}
    rows = (
        await db_session.execute(select(BillingPlan).order_by(BillingPlan.sort_order))
    ).scalars()
    team = next(row for row in rows if row.plan_key == "team")
    assert team.quota_limits["seats"] == {
        "soft_limit": 20,
        "hard_limit": 25,
        "reset_window": "none",
    }
    assert team.provider_prices == {
        "stripe": {"month": "price_team_month_placeholder", "year": "price_team_year_placeholder"}
    }
    active = [plan.plan_key for plan in await plan_catalog.list_active_plans(db_session)]
    assert active == ["team", "business"]
    assert await plan_catalog.plan_for_price(
        db_session, provider="stripe", price_id="price_team_year_placeholder"
    ) == ("team", "year")
    assert await plan_catalog.plan_for_price(db_session, provider="stripe", price_id=None) is None
    assert await plan_catalog.get_plan(db_session, "free") is None
    assert (await plan_catalog.get_plan(db_session, "free", include_inactive=True)) is not None

    code, listed = await _cli(db_session, "list")
    assert code == 0
    assert {p["plan_key"]: p["providers"] for p in listed["plans"]}["business"] == {
        "stripe": ["month"]
    }
    exported = tmp_path / "out.json"
    code, result = await _cli(db_session, "export", "--file", str(exported))
    assert code == 0 and result["exported"] == 3
    assert {p["plan_key"] for p in json.loads(exported.read_text())["plans"]} == {
        "free",
        "team",
        "business",
    }
    # Re-import is an idempotent upsert.
    code, _ = await _cli(db_session, "import", "--file", str(exported))
    assert code == 0
    count = len((await db_session.execute(select(BillingPlan))).scalars().all())
    assert count == 3


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (
            {"plans": [{"plan_key": "x", "display_name": "X", "quota_limits": {"bogus": {}}}]},
            "unknown quota types: bogus",
        ),
        ({"plans": [{"plan_key": "Bad Key", "display_name": "X"}]}, "plan_key"),
        (
            {"plans": [{"plan_key": "x", "display_name": "X", "stage_limits": {"rerank": "yes"}}]},
            "stage_limits",
        ),
        (
            {
                "plans": [
                    {
                        "plan_key": "x",
                        "display_name": "X",
                        "display_prices": {"month": {"amount_minor": -1, "currency": "usd"}},
                    }
                ]
            },
            "display_prices",
        ),
        (
            {
                "plans": [
                    {
                        "plan_key": "x",
                        "display_name": "X",
                        "provider_prices": {"stripe": {"week": "price_1"}},
                    }
                ]
            },
            "provider_prices",
        ),
        ({"plans": [{"plan_key": "x", "display_name": "X", "card_number": "4242"}]}, "card_number"),
        (
            {
                "plans": [
                    {"plan_key": "x", "display_name": "X"},
                    {"plan_key": "x", "display_name": "Y"},
                ]
            },
            "duplicate",
        ),
        ({"plans": {}}, '"plans" list'),
        ([], '"plans" list'),
    ],
)
@pytest.mark.asyncio
async def test_import_rejects_invalid_files_without_writing(
    db_session: AsyncSession, tmp_path: Path, document: Any, message: str
) -> None:
    path = tmp_path / "plans.json"
    path.write_text(json.dumps(document))
    code, result = await _cli(db_session, "import", "--file", str(path))
    assert code == 2 and result["error"] == "invalid_plans"
    assert message in result["message"]
    assert (await db_session.execute(select(BillingPlan))).scalars().all() == []


@pytest.mark.asyncio
async def test_import_reports_unreadable_files(db_session: AsyncSession, tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    code, result = await _cli(db_session, "import", "--file", str(broken))
    assert code == 2 and "cannot read broken.json" in result["message"]
    code, result = await _cli(db_session, "import", "--file", str(tmp_path / "missing.json"))
    assert code == 2


def test_file_is_required_for_import_and_export() -> None:
    module = _load()
    for command in ("import", "export"):
        with pytest.raises(SystemExit):
            module._parse_args([command])


def test_soft_limit_above_hard_limit_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PlanDefinition.model_validate(
            {
                "plan_key": "x",
                "display_name": "X",
                "quota_limits": {"seats": {"soft_limit": 9, "hard_limit": 1}},
            }
        )
    with pytest.raises(ValidationError):
        PlanDefinition.model_validate(
            {"plan_key": "x", "display_name": "X", "stage_limits": {"": True}}
        )
