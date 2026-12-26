# ruff: noqa: I001
"""Routes of data scan policies, findings, insights, and rescans (1.9.0, R19-06)."""

from tests.cov_http3_support import seed_org, seed_user

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, rescan
from app.core.config import settings
from app.models.ai_content import DataScanRun
from app.models.enums import OrganizationRole
from app.models.outbox import OutboxMessage
from app.models.usage import AuditLog
from tests.ai_content_support import SSN, SSN_TEXT
from tests.ai_scan_support import add_chunks, make_detector, scan_on  # noqa: F401
from tests.ai_security_support import factory_of, make_collection, make_document

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/data-scan"


async def _owner(session: AsyncSession) -> tuple[Any, Any, dict[str, str]]:
    org = await seed_org(session)
    user, headers = await seed_user(session, org, OrganizationRole.owner)
    return org, user, headers


def _policy(detector_id: Any, **values: Any) -> dict[str, Any]:
    return {
        "name": "Personal data",
        "detector_ids": [str(detector_id)],
        "action": "restrict_from_ai",
        **values,
    }


async def _runs(session: AsyncSession, organization_id: UUID) -> list[DataScanRun]:
    stmt = (
        select(DataScanRun)
        .where(DataScanRun.organization_id == organization_id)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars().all())


async def test_policies_are_kept_but_not_enforced_with_the_flag_off(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    gate.forget_all()
    org, _, headers = await _owner(db_session)
    detector = await make_detector(db_session, org.id)
    await db_session.commit()
    created = await cov_client.post(f"{BASE}/policies", headers=headers, json=_policy(detector.id))
    assert created.status_code == 201, created.text
    listed = (await cov_client.get(f"{BASE}/policies", headers=headers)).json()
    assert (listed["enforced"], [item["id"] for item in listed["items"]]) == (
        False,
        [created.json()["id"]],
    )
    assert await _runs(db_session, org.id) == []
    refused = await cov_client.post(
        f"{BASE}/rescan", headers={**headers, "Idempotency-Key": "first-key"}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "data_scan_disabled"
    gate.forget_all()


async def test_a_policy_change_and_a_detector_change_start_a_rescan(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    scan_on: None,  # noqa: F811
) -> None:
    org, _, headers = await _owner(db_session)
    regex = {
        "kind": "regex",
        "name": "Cases",
        "config": {
            "pattern": r"CASE-\d{4}",
            "positive_examples": ["CASE-1234"],
            "negative_examples": ["CASE-12"],
        },
    }
    detector = (
        await cov_client.post("/api/v1/content-detectors", headers=headers, json=regex)
    ).json()
    url = f"/api/v1/content-detectors/{detector['id']}"
    change = {"name": "Cases", "config": regex["config"], "enabled": True}
    unused = await cov_client.put(url, headers=headers, json={**change, "version": 1})
    assert unused.status_code == 200, unused.text
    assert await _runs(db_session, org.id) == []

    created = (
        await cov_client.post(f"{BASE}/policies", headers=headers, json=_policy(detector["id"]))
    ).json()
    (run,) = await _runs(db_session, org.id)
    assert (run.trigger, run.restart_requested) == ("policy_changed", False)
    await cov_client.put(url, headers=headers, json={**change, "version": 2})
    (run,) = await _runs(db_session, org.id)
    assert run.restart_requested

    policy_url = f"{BASE}/policies/{created['id']}"
    body = _policy(detector["id"], name="Renamed", action="warn", version=1)
    updated = await cov_client.put(policy_url, headers=headers, json=body)
    assert updated.status_code == 200 and updated.json()["version"] == 2
    stale = await cov_client.put(policy_url, headers=headers, json=body)
    assert (stale.status_code, stale.json()["detail"]["code"]) == (409, "policy_changed")
    logged = await db_session.scalars(
        select(AuditLog.action).where(AuditLog.resource_id == UUID(created["id"]))
    )
    assert {item.rsplit(".", 1)[1] for item in logged} == {"created", "updated"}


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ({"detector_ids": [str(uuid4())]}, "unknown_detector"),
        ({"scope": "collections", "collection_ids": [str(uuid4())]}, "unknown_collection"),
        ({"scope": "connector_sources", "source_ids": [str(uuid4())]}, "unknown_source"),
        ({"scope": "collections"}, None),
        ({"collection_ids": [str(uuid4())]}, None),
        ({"min_confidence": "low"}, None),
        ({"name": "   "}, None),
        ({"action": "delete"}, None),
    ],
)
async def test_a_policy_that_cannot_work_is_refused(
    cov_client: AsyncClient, db_session: AsyncSession, values: dict[str, Any], code: str | None
) -> None:
    org, _, headers = await _owner(db_session)
    detector = await make_detector(db_session, org.id)
    await db_session.commit()
    body = _policy(detector.id, **values)
    response = await cov_client.post(f"{BASE}/policies", headers=headers, json=body)
    assert response.status_code == 422, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code


async def test_names_are_unique_and_policies_are_capped(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, headers = await _owner(db_session)
    detector = await make_detector(db_session, org.id)
    await db_session.commit()
    body = _policy(detector.id)
    codes = []
    await cov_client.post(f"{BASE}/policies", headers=headers, json=body)
    for limit in (5, 1):
        monkeypatch.setattr(settings, "ai_security_max_data_scan_policies", limit)
        twice = await cov_client.post(f"{BASE}/policies", headers=headers, json=body)
        codes.append((twice.status_code, twice.json()["detail"]["code"]))
    assert codes == [(409, "policy_exists"), (409, "policy_limit")]


async def test_scan_review_and_insights(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    scan_on: None,  # noqa: F811
) -> None:
    org, user, headers = await _owner(db_session)
    documents = [await make_document(db_session, org, user) for _ in range(3)]
    for document in documents:
        await add_chunks(db_session, document, [SSN_TEXT])
    await make_collection(db_session, org, user, documents[:1])
    detector = await make_detector(db_session, org.id)
    await db_session.commit()

    key = {**headers, "Idempotency-Key": "scan-key-1"}
    for wrong in ({}, {"Idempotency-Key": "short"}, {"Idempotency-Key": "with space key"}):
        refused = await cov_client.post(f"{BASE}/rescan", headers={**headers, **wrong})
        assert refused.status_code == 400
    started = await cov_client.post(f"{BASE}/rescan", headers=key)
    assert started.status_code == 202 and started.json()["documents_total"] == 3
    again = await cov_client.post(f"{BASE}/rescan", headers=key)
    assert again.json()["id"] == started.json()["id"]
    running = await cov_client.post(
        f"{BASE}/rescan", headers={**headers, "Idempotency-Key": "scan-key-2"}
    )
    assert running.json()["detail"]["code"] == "rescan_running"
    active = (await cov_client.get(f"{BASE}/insights", headers=headers)).json()
    assert active["active_rescan"]["id"] == started.json()["id"]
    assert (active["documents_scanned"], active["last_full_scan_at"]) == (0, None)
    assert active["documents_failed"] is None

    body = _policy(detector.id)
    await cov_client.post(f"{BASE}/policies", headers=headers, json=body)
    run_id = UUID(started.json()["id"])
    while await rescan.run_batch(org.id, run_id, session_factory=factory_of(db_session)):
        pass
    for document in documents:  # the requests of a test share its session
        await db_session.refresh(document)
    insights = (await cov_client.get(f"{BASE}/insights", headers=headers)).json()
    counted = ("documents_total", "documents_scanned", "documents_restricted")
    assert [insights[name] for name in counted] == [3, 3, 3]
    assert insights["active_rescan"] is None and insights["last_full_scan_at"]
    assert insights["documents_failed"] == 0
    assert insights["by_detector"][0]["findings"] == 3
    assert [item["documents"] for item in insights["by_collection"]] == [1]
    assert insights["documents_over_shared"] >= 2

    first = (await cov_client.get(f"{BASE}/findings?limit=2", headers=headers)).json()
    rest = await cov_client.get(
        f"{BASE}/findings", headers=headers, params={"cursor": first["next_cursor"], "limit": 2}
    )
    items = first["items"] + rest.json()["items"]
    assert len({item["id"] for item in items}) == 3 and rest.json()["next_cursor"] is None
    assert SSN not in first.__repr__() + rest.text
    assert items[0]["document_name"] and items[0]["document_restricted_from_ai"]
    filters = {
        "status": "open",
        "detector_id": str(detector.id),
        "document_id": items[0]["document_id"],
        "confidence": items[0]["confidence"],
        "over_shared": str(items[0]["over_shared"]).lower(),
    }
    found = await cov_client.get(f"{BASE}/findings", headers=headers, params=filters)
    assert [item["id"] for item in found.json()["items"]] == [items[0]["id"]]
    nothing = await cov_client.get(
        f"{BASE}/findings", headers=headers, params={"status": "accepted"}
    )
    assert nothing.json() == {"items": [], "next_cursor": None}
    bad = await cov_client.get(f"{BASE}/findings?cursor=broken", headers=headers)
    assert bad.status_code == 400

    url = f"{BASE}/findings/{items[0]['id']}"
    accepted = await cov_client.patch(url, headers=headers, json={"status": "accepted"})
    assert accepted.status_code == 200 and accepted.json()["reviewed_by_id"] == str(user.id)
    queued = await db_session.scalars(
        select(OutboxMessage).where(OutboxMessage.task_name == rescan.DOCUMENT_TASK)
    )
    assert [row.kwargs["document_id"] for row in queued] == [items[0]["document_id"]]
    by_hand = await cov_client.patch(url, headers=headers, json={"status": "remediated"})
    assert by_hand.status_code == 422
    await db_session.execute(
        rescan.DataScanRun.__table__.metadata.tables["content_findings"]
        .update()
        .values(status="remediated")
    )
    await db_session.commit()
    gone = await cov_client.patch(url, headers=headers, json={"status": "accepted"})
    assert (gone.status_code, gone.json()["detail"]["code"]) == (409, "finding_remediated")


async def test_a_review_with_the_flag_off_queues_nothing(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    scan_on: None,  # noqa: F811
) -> None:
    from tests.ai_scan_support import findings_of, make_policy

    org, user, headers = await _owner(db_session)
    document = await make_document(db_session, org, user)
    await add_chunks(db_session, document, [SSN_TEXT])
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
    await db_session.commit()
    await rescan.rescan_document(org.id, document.id, session_factory=factory_of(db_session))
    (finding,) = await findings_of(db_session, document.id)
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", False)
    gate.forget_all()
    url = f"{BASE}/findings/{finding.id}"
    assert (
        await cov_client.patch(url, headers=headers, json={"status": "accepted"})
    ).status_code == 200
    queued = await db_session.scalars(
        select(OutboxMessage).where(OutboxMessage.task_name == rescan.DOCUMENT_TASK)
    )
    assert list(queued) == []


@pytest.mark.isolation
async def test_roles_and_other_organizations(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    scan_on: None,  # noqa: F811
) -> None:
    from tests.ai_scan_support import findings_of, make_policy

    org, user, _ = await _owner(db_session)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, _, stranger = await _owner(db_session)
    document = await make_document(db_session, org, user)
    await add_chunks(db_session, document, [SSN_TEXT])
    detector = await make_detector(db_session, org.id)
    policy = await make_policy(db_session, org.id, [detector], "warn")
    await db_session.commit()
    await rescan.rescan_document(org.id, document.id, session_factory=factory_of(db_session))
    (finding,) = await findings_of(db_session, document.id)
    body = _policy(detector.id)
    key = {"Idempotency-Key": "a-valid-key"}
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("GET", "/policies", {}),
        ("POST", "/policies", {"json": body}),
        ("PUT", f"/policies/{policy.id}", {"json": {**body, "version": 1}}),
        ("GET", "/findings", {}),
        ("PATCH", f"/findings/{finding.id}", {"json": {"status": "accepted"}}),
        ("GET", "/insights", {}),
        ("POST", "/rescan", {}),
    ]
    for method, path, values in calls:
        refused = await cov_client.request(method, BASE + path, headers={**member, **key}, **values)
        assert refused.status_code == 403, (method, path)
        anonymous = await cov_client.request(method, BASE + path, headers=key, **values)
        assert anonymous.status_code == 401, (method, path)

    answers = {
        path: await cov_client.request(method, BASE + path, headers={**stranger, **key}, **values)
        for method, path, values in calls
        if (method, path) != ("POST", "/policies")
    }
    assert answers[f"/policies/{policy.id}"].status_code == 404
    assert answers[f"/findings/{finding.id}"].status_code == 404
    assert answers["/policies"].json()["items"] == answers["/findings"].json()["items"] == []
    assert answers["/insights"].json()["documents_total"] == 0
    assert answers["/rescan"].json()["documents_total"] == 0
    foreign = await cov_client.post(f"{BASE}/policies", headers=stranger, json=body)
    assert foreign.json()["detail"]["code"] == "unknown_detector"
