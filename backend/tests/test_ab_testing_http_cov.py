"""HTTP route coverage for /ab-experiments (CRUD, variants, runs, approvals)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ab_testing.repositories.ab_testing import AbTestingRepository
from app.models.evaluation import EvaluationSet
from app.models.rag_profile import RagProfile

pytest_plugins = ["tests.cov_http_helpers"]

BASE = "/api/v1/ab-experiments"


async def _eval_set(db: AsyncSession, org) -> EvaluationSet:
    es = EvaluationSet(organization_id=org.id, name=f"ES-{uuid4().hex[:4]}")
    db.add(es)
    await db.flush()
    return es


async def _create(client, admin_h, db, org, admin_user, name="Exp"):
    es = await _eval_set(db, org)
    exp = await AbTestingRepository().create_experiment(
        db,
        organization_id=org.id,
        name=name,
        description=None,
        evaluation_set_id=es.id,
        metrics_config={},
        created_by_id=admin_user.id,
    )
    exp_id = str(exp.id)
    await db.commit()
    db.expire_all()
    return {"id": exp_id, "name": name, "status": "draft"}


@pytest.mark.asyncio
async def test_create_experiment_success(client, admin_h, db, org):
    es = await _eval_set(db, org)
    r = await client.post(
        BASE, json={"name": " Exp ", "evaluation_set_id": str(es.id)}, headers=admin_h
    )
    assert r.status_code == 201
    assert r.json()["name"] == "Exp"
    assert r.json()["variants"] == []


async def _start_run_via_repo(db, org, experiment_id: str, *, stubs: bool = True) -> str:
    repo = AbTestingRepository()
    exp = await repo.get_experiment(db, experiment_id=UUID(experiment_id), organization_id=org.id)
    assert exp is not None
    run = await repo.create_experiment_run(
        db,
        experiment_id=exp.id,
        status="running",
        triggered_by_id=None,
        started_at=datetime.now(UTC),
    )
    await repo.update_experiment(db, exp, status="running")
    for variant in exp.variants if stubs else []:
        await repo.create_variant_run(
            db,
            experiment_run_id=run.id,
            variant_id=variant.id,
            evaluation_run_id=None,
            status="queued",
        )
    run_id = str(run.id)
    await db.commit()
    db.expire_all()
    return run_id


@pytest.mark.asyncio
async def test_start_run_success(client, admin_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    v = await client.post(f"{BASE}/{eid}/variants", json={"label": "A"}, headers=admin_h)
    assert v.status_code == 201
    r = await client.post(f"{BASE}/{eid}/runs", json={}, headers=admin_h)
    assert r.status_code == 201
    assert len(r.json()["variant_summaries"]) == 1
    assert r.json()["variant_summaries"][0]["variant_label"] == "A"


@pytest.mark.asyncio
async def test_finalize_run_with_variant_runs(client, admin_h, db, org, admin_user):
    """Regression: finalize serialises variant_runs[*].variant without lazy loading."""
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    v = await client.post(f"{BASE}/{eid}/variants", json={"label": "A"}, headers=admin_h)
    assert v.status_code == 201
    run_id = await _start_run_via_repo(db, org, eid)
    fin = await client.post(f"{BASE}/{eid}/runs/{run_id}/finalize", headers=admin_h)
    assert fin.status_code == 200, fin.text
    assert fin.json()["status"] == "completed"
    assert len(fin.json()["variant_summaries"]) == 1
    assert fin.json()["variant_summaries"][0]["variant_label"] == "A"
    lst = await client.get(f"{BASE}/{eid}/runs", headers=admin_h)
    assert lst.status_code == 200
    assert len(lst.json()["items"][0]["variant_summaries"]) == 1


@pytest.mark.asyncio
async def test_create_get_list_update_delete(client, admin_h, member_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    assert exp["name"] == "Exp"
    assert exp["status"] == "draft"
    eid = exp["id"]

    got = await client.get(f"{BASE}/{eid}", headers=member_h)
    assert got.status_code == 200
    assert got.json()["experiment_id"] == eid

    lst = await client.get(BASE, headers=member_h, params={"limit": 5})
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert lst.json()["items"][0]["experiment_id"] == eid

    upd = await client.patch(f"{BASE}/{eid}", json={"name": "Renamed"}, headers=admin_h)
    assert upd.status_code == 200
    assert upd.json()["name"] == "Renamed"

    assert (await client.delete(f"{BASE}/{eid}", headers=admin_h)).status_code == 204
    assert (await client.get(f"{BASE}/{eid}", headers=admin_h)).status_code == 404


@pytest.mark.asyncio
async def test_invalid_ids_and_unknown_experiment(client, admin_h):
    bad = await client.get(f"{BASE}/not-a-uuid", headers=admin_h)
    assert bad.status_code in (400, 404, 422)
    missing = str(uuid4())
    for method, path, body in [
        ("get", f"{BASE}/{missing}", None),
        ("patch", f"{BASE}/{missing}", {"name": "x"}),
        ("delete", f"{BASE}/{missing}", None),
        ("post", f"{BASE}/{missing}/variants", {"label": "A"}),
        ("delete", f"{BASE}/{missing}/variants/{uuid4()}", None),
        ("post", f"{BASE}/{missing}/runs", {}),
        ("get", f"{BASE}/{missing}/runs", None),
        ("post", f"{BASE}/{missing}/runs/{uuid4()}/finalize", None),
        ("post", f"{BASE}/{missing}/variants/{uuid4()}/approve", {}),
        ("post", f"{BASE}/{missing}/variants/{uuid4()}/reject", {}),
    ]:
        kwargs = {"headers": admin_h}
        if body is not None:
            kwargs["json"] = body
        r = await getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, (method, path, r.text)
        assert r.json()["detail"] == "Experiment not found"


@pytest.mark.asyncio
async def test_org_isolation(client, admin_h, other_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    assert (await client.get(f"{BASE}/{eid}", headers=other_h)).status_code == 404
    assert (await client.delete(f"{BASE}/{eid}", headers=other_h)).status_code == 404
    other_list = await client.get(BASE, headers=other_h)
    assert other_list.json()["total"] == 0


@pytest.mark.asyncio
async def test_member_cannot_mutate(client, admin_h, member_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    r = await client.patch(f"{BASE}/{eid}", json={"name": "z"}, headers=member_h)
    assert r.status_code == 403
    assert (await client.delete(f"{BASE}/{eid}", headers=member_h)).status_code == 403
    r = await client.post(f"{BASE}/{eid}/runs", json={}, headers=member_h)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_variant_lifecycle_and_run_flow(client, admin_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]

    bad = await client.post(
        f"{BASE}/{eid}/variants",
        json={"label": "A", "rag_profile_id": str(uuid4())},
        headers=admin_h,
    )
    assert bad.status_code == 404
    assert bad.json()["detail"] == "RAG profile not found"

    profile = RagProfile(organization_id=org.id, name="P1", config={}, is_default=False)
    db.add(profile)
    await db.flush()

    v1 = await client.post(
        f"{BASE}/{eid}/variants",
        json={"label": "Control", "rag_profile_id": str(profile.id)},
        headers=admin_h,
    )
    assert v1.status_code == 201, v1.text
    v2 = await client.post(f"{BASE}/{eid}/variants", json={"label": "Challenger"}, headers=admin_h)
    assert v2.status_code == 201
    v1id, v2id = v1.json()["variant_id"], v2.json()["variant_id"]

    r = await client.delete(f"{BASE}/{eid}/variants/{uuid4()}", headers=admin_h)
    assert r.status_code == 404 and r.json()["detail"] == "Variant not found"

    run_id = await _start_run_via_repo(db, org, eid, stubs=False)

    # Running experiment locks changes
    assert (await client.post(f"{BASE}/{eid}/runs", json={}, headers=admin_h)).status_code == 409
    r = await client.patch(f"{BASE}/{eid}", json={"name": "n"}, headers=admin_h)
    assert r.status_code == 409
    assert (await client.delete(f"{BASE}/{eid}", headers=admin_h)).status_code == 409
    r = await client.post(f"{BASE}/{eid}/variants", json={"label": "C"}, headers=admin_h)
    assert r.status_code == 409
    r = await client.delete(f"{BASE}/{eid}/variants/{v2id}", headers=admin_h)
    assert r.status_code == 409
    r = await client.post(f"{BASE}/{eid}/variants/{v1id}/approve", json={}, headers=admin_h)
    assert r.status_code == 409

    runs = await client.get(f"{BASE}/{eid}/runs", headers=admin_h)
    assert runs.status_code == 200 and runs.json()["total"] == 1
    one = await client.get(f"{BASE}/{eid}/runs/{run_id}", headers=admin_h)
    assert one.status_code == 200 and one.json()["experiment_run_id"] == run_id
    assert (await client.get(f"{BASE}/{eid}/runs/{uuid4()}", headers=admin_h)).status_code == 404

    r = await client.post(f"{BASE}/{eid}/runs/{uuid4()}/finalize", headers=admin_h)
    assert r.status_code == 404
    fin = await client.post(f"{BASE}/{eid}/runs/{run_id}/finalize", headers=admin_h)
    assert fin.status_code == 200, fin.text
    assert fin.json()["status"] == "completed"
    again = await client.post(f"{BASE}/{eid}/runs/{run_id}/finalize", headers=admin_h)
    assert again.status_code == 409

    ap = await client.post(
        f"{BASE}/{eid}/variants/{v1id}/approve",
        json={"note": "ship", "set_as_default_profile": True},
        headers=admin_h,
    )
    assert ap.status_code == 200, ap.text
    assert ap.json()["approval_status"] == "approved"
    await db.refresh(profile)
    assert profile.is_default is True

    r = await client.post(f"{BASE}/{eid}/variants/{v1id}/approve", json={}, headers=admin_h)
    assert r.status_code == 409
    r = await client.post(f"{BASE}/{eid}/variants/{v1id}/reject", json={}, headers=admin_h)
    assert r.status_code == 409

    rej = await client.post(
        f"{BASE}/{eid}/variants/{v2id}/reject", json={"note": "no"}, headers=admin_h
    )
    assert rej.status_code == 200 and rej.json()["approval_status"] == "rejected"
    r = await client.post(f"{BASE}/{eid}/variants/{uuid4()}/reject", json={}, headers=admin_h)
    assert r.status_code == 404
    r = await client.post(f"{BASE}/{eid}/variants/{uuid4()}/approve", json={}, headers=admin_h)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_remove_variant_ok(client, admin_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    v = await client.post(f"{BASE}/{eid}/variants", json={"label": "A"}, headers=admin_h)
    vid = v.json()["variant_id"]
    r = await client.delete(f"{BASE}/{eid}/variants/{vid}", headers=admin_h)
    assert r.status_code == 204
    repo = AbTestingRepository()
    gone = await repo.get_variant(db, variant_id=UUID(vid), experiment_id=UUID(eid))
    assert gone is None


@pytest.mark.asyncio
async def test_get_run_with_variant_runs(client, admin_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    await client.post(f"{BASE}/{eid}/variants", json={"label": "A"}, headers=admin_h)
    run_id = await _start_run_via_repo(db, org, eid)
    r = await client.get(f"{BASE}/{eid}/runs/{run_id}", headers=admin_h)
    assert r.status_code == 200
    assert len(r.json()["variant_summaries"]) == 1


@pytest.mark.asyncio
async def test_add_variant_with_prompt_version_and_bad_uuid(client, admin_h, db, org, admin_user):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    pv = str(uuid4())
    ok = await client.post(
        f"{BASE}/{eid}/variants",
        json={"label": "P", "prompt_template_version_id": pv, "model_profile_key": "fast"},
        headers=admin_h,
    )
    assert ok.status_code == 201
    assert ok.json()["prompt_template_version_id"] == pv
    assert ok.json()["model_profile_key"] == "fast"
    assert ok.json()["approval_status"] == "pending"
    bad = await client.post(
        f"{BASE}/{eid}/variants",
        json={"label": "P2", "prompt_template_version_id": "nope"},
        headers=admin_h,
    )
    assert bad.status_code in (400, 404, 422)
