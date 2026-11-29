"""Extra coverage for the public status page: outage rollup, private data, no org."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.core.config import settings
from app.interfaces.http import public_status
from tests import test_public_status_f184 as base

public_client = base.public_client


@pytest.mark.asyncio
async def test_unconfigured_status_page_reports_operational(public_client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "public_status_organization_slug", "")
    r = await public_client.get(f"{settings.api_prefix}/status")
    assert r.status_code == 200
    body = r.json()
    assert body["overall_status"] == "operational"
    assert body["headline"] == "All systems operational"
    assert body["current_incidents"] == [] and body["recent_history"] == []
    assert {c["status"] for c in body["components"]} == {"operational"}


@pytest.mark.asyncio
async def test_unknown_slug_is_treated_as_operational(public_client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "public_status_organization_slug", "does-not-exist")
    r = await public_client.get(f"{settings.api_prefix}/status")
    assert r.status_code == 200
    assert r.json()["overall_status"] == "operational"


@pytest.mark.asyncio
async def test_high_severity_incident_is_an_outage_and_private_data_hidden(
    public_client, db_session, monkeypatch
) -> None:
    org = await base._seed_public_org(db_session)
    monkeypatch.setattr(settings, "public_status_organization_slug", org.slug)
    await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Search is down",
        status="investigating",
        severity="critical",
        affected_services=["search"],
    )
    private = await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Internal billing glitch",
        status="investigating",
        severity="critical",
        affected_services=["api"],
    )
    private.is_public = False
    # an incident scheduled in the future is not "current" yet
    await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Future problem",
        status="investigating",
        severity="high",
        started_at=datetime.now(UTC) + timedelta(days=1),
    )
    await db_session.commit()

    r = await public_client.get(f"{settings.api_prefix}/status")
    assert r.status_code == 200
    body = r.json()
    assert body["overall_status"] == "outage"
    assert body["headline"] == public_status._STATUS_COPY["outage"][0]
    titles = [i["title"] for i in body["current_incidents"]]
    assert titles == ["Search is down"]
    assert "Internal billing glitch" not in r.text
    by_key = {c["key"]: c for c in body["components"]}
    assert by_key["answering"]["status"] == "outage"
    assert by_key["answering"]["affected_services"] == ["search"]
    assert by_key["answering"]["updated_at"] is not None
    assert {c["status"] for k, c in by_key.items() if k != "answering"} == {"operational"}


def _incident(severity: str, **kw) -> SimpleNamespace:
    return SimpleNamespace(
        title=kw.get("title", "Search issue"),
        message=kw.get("message", ""),
        severity=severity,
        affected_services=kw.get("services", ["search"]),
        updated_at=kw.get("updated_at"),
    )


def test_component_state_severity_mapping() -> None:
    kw = ("search",)
    assert (
        public_status._component_state(
            incidents=[_incident("critical")], current_maintenance_active=False, keywords=kw
        )
        == "outage"
    )
    assert (
        public_status._component_state(
            incidents=[_incident("high"), _incident("low")],
            current_maintenance_active=False,
            keywords=kw,
        )
        == "outage"
    )
    assert (
        public_status._component_state(
            incidents=[_incident("low")], current_maintenance_active=False, keywords=kw
        )
        == "degraded"
    )
    # unrecognised severity ranks last and is reported as unknown
    assert (
        public_status._component_state(
            incidents=[_incident("weird")], current_maintenance_active=False, keywords=kw
        )
        == "unknown"
    )
    assert (
        public_status._component_state(
            incidents=[_incident("high", services=["other"], title="x")],
            current_maintenance_active=False,
            keywords=kw,
        )
        == "operational"
    )


def test_maintenance_detection_and_overall_rollup() -> None:
    maint = _incident("low", title="Planned maintenance", services=[])
    assert public_status._is_maintenance_incident(maint) is True
    assert (
        public_status._component_state(
            incidents=[maint], current_maintenance_active=True, keywords=("search",)
        )
        == "maintenance"
    )
    assert (
        public_status._component_state(
            incidents=[maint], current_maintenance_active=False, keywords=("search",)
        )
        == "operational"
    )

    def comp(status: str) -> SimpleNamespace:
        return SimpleNamespace(status=status)

    assert public_status._overall_state([]) == "unknown"
    assert public_status._overall_state([comp("operational"), comp("degraded")]) == "degraded"
    assert public_status._overall_state([comp("outage"), comp("degraded")]) == "outage"
    assert public_status._overall_state([comp("outage"), comp("maintenance")]) == "maintenance"
    assert public_status._overall_state([comp("operational"), comp("unknown")]) == "unknown"
    assert public_status._overall_state([comp("operational")] * 2) == "operational"


def test_utc_normalisation_and_severity_rank() -> None:
    assert public_status._as_utc_datetime(None) is None
    naive = datetime(2026, 1, 1, 12, 0)
    assert public_status._as_utc_datetime(naive) == naive.replace(tzinfo=UTC)
    aware = datetime(2026, 1, 1, 12, 0, tzinfo=timezone_plus_two())
    assert public_status._as_utc_datetime(aware) == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    assert public_status._severity_rank("critical") < public_status._severity_rank("low")
    assert public_status._severity_rank("???") == 99
    assert public_status._component_updated_at([], keywords=("search",)) is None


def timezone_plus_two():
    from datetime import timezone

    return timezone(timedelta(hours=2))
