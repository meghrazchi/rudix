"""The run routes of R18-09: options, idempotency, items, D21, actions and isolation."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

import csv
import io
import json
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_quality_gate_service_account import (
    _make_admin,
    _svc_headers,
    _user_headers,
    client,  # noqa: F401  (fixture)
)

from app.application.evaluations import run_creation
from app.models.document import Document
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.workers.evaluation import tasks as evaluation_task_module
from tests.evaluation_pinned_support import _items, _publish, _run, _setup, _start

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]
BASE = "/api/v1/evaluations"
NONE_ID = "00000000-0000-0000-0000-000000000001"


class World:
    def __init__(self) -> None:
        self.enqueued: list[str] = []
        self.run_id = ""
        self.set_id = ""
        self.org_id = uuid4()
        self.doc_id = uuid4()
        self.owner: dict[str, str] = {}
        self.viewer: dict[str, str] = {}
        self.stranger: dict[str, str] = {}


async def _member(session: AsyncSession, org: Organization, role: str) -> dict[str, str]:
    user = User(
        organization_id=org.id,
        external_auth_id=f"m-{uuid4().hex[:8]}",
        email=f"m-{uuid4().hex[:8]}@test.com",
    )
    session.add(user)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    await session.commit()
    return _user_headers(user, org)


async def _world(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *,
    config: dict[str, Any] | None = None,
    questions: list[str] | None = None,
) -> World:
    world = World()
    _, run_id, org_id, doc_id = await _setup(session, monkeypatch, questions, config=config)
    run = await _run(session, run_id)
    await _publish(session, run, org_id)
    world.run_id, world.set_id = run_id, str(run.evaluation_set_id)
    world.org_id, world.doc_id = org_id, doc_id
    org = await session.get(Organization, org_id)
    assert org is not None
    world.owner = await _member(session, org, OrganizationRole.admin.value)
    world.viewer = await _member(session, org, OrganizationRole.viewer.value)
    other_user, other_org = await _make_admin(session)
    world.stranger = _user_headers(other_user, other_org)

    async def fake_enqueue(task: Any, run: str, **kwargs: Any) -> Any:
        world.enqueued.append(run)
        return SimpleNamespace(id="task")

    monkeypatch.setattr(run_creation, "enqueue", fake_enqueue)
    return world


def _body(world: World, **config: Any) -> dict[str, Any]:
    return {"evaluation_set_id": world.set_id, "config": config}


async def test_start_options_dry_run_and_idempotency(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    url = f"{BASE}/run"
    # A cost limit is only accepted for models with a price.
    monkeypatch.setattr(
        "app.core.config.settings.model_price_catalog",
        '{"openai": {"*": {"input": 1, "output": 2}}}',
    )
    body = _body(world, trials=2, dataset_version=1, max_cost_usd=5, split="all")

    judged = _body(world, trials=2, max_cost_usd=5, metric_options={"faithfulness": True})
    judged["config"]["dataset_version"] = 1
    dry = await client.post(url, headers=world.owner, json={**judged, "dry_run": True})
    assert dry.status_code == 200, dry.text
    assert dry.json()["items"] == 6 and dry.json()["estimate"]["basis"] == "history"
    assert dry.json()["max_cost_usd"] == 5 and dry.json()["judge"] is not None
    assert world.enqueued == []
    denied = await client.post(url, headers=world.viewer, json=body)
    assert denied.status_code == 403
    foreign = await client.post(url, headers=world.stranger, json=body)
    assert foreign.status_code == 404

    keyed = {**world.owner, "Idempotency-Key": "release-check-1"}
    first = await client.post(url, headers=keyed, json=body)
    assert first.status_code == 202, first.text
    again = await client.post(url, headers=keyed, json=body)
    assert again.json()["evaluation_run_id"] == first.json()["evaluation_run_id"]
    assert again.json()["replayed"] is True and len(world.enqueued) == 1
    other = await client.post(url, headers=keyed, json=_body(world, trials=3))
    assert other.status_code == 409 and other.json()["error"]["code"] == "idempotency_key_reused"
    bad = await client.post(url, headers={**world.owner, "Idempotency-Key": "x"}, json=body)
    assert bad.status_code == 400

    run = await _run(db_session, first.json()["evaluation_run_id"])
    assert run.config["run_engine"] == "v2" and run.config["max_cost_usd"] == 5
    assert run.dataset_version_id is not None
    missing = await client.post(url, headers=world.owner, json=_body(world, dataset_version=9))
    assert missing.status_code == 404
    wrong = await client.post(url, headers=world.owner, json=_body(world, executor="agent_task"))
    assert wrong.status_code == 422
    monkeypatch.setattr("app.core.config.settings.feature_enable_evaluation_run_engine_v2", False)
    off = await client.post(url, headers=world.owner, json=_body(world, trials=2))
    assert off.json()["error"]["code"] == "requires_run_engine_v2"


async def test_detail_items_and_export_apply_current_document_access(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    base = f"{BASE}/runs/{world.run_id}"

    detail = (await client.get(base, headers=world.owner)).json()
    assert detail["outcome"] == "passed" and detail["progress"]["items_done"] == 3
    assert detail["engine"] == "v2" and detail["fingerprint"]
    assert [t["items_done"] for t in detail["progress"]["targets"]] == [3]
    assert detail["totals"]["cost_limit_enforced"] is True
    assert detail["results"]["items"][0]["answer_restricted"] is False

    page = await client.get(f"{base}/items?limit=2", headers=world.owner)
    assert page.status_code == 200, page.text
    first = page.json()
    assert first["items"][0]["result"]["generated_answer"]
    assert first["items"][0]["result"]["details"]["selected_chunks"][0]["text_snippet"]
    rest = (
        await client.get(f"{base}/items?limit=2&cursor={first['next_cursor']}", headers=world.owner)
    ).json()
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None
    ids = [i["item_id"] for i in (*first["items"], *rest["items"])]
    assert len(set(ids)) == 3
    none = await client.get(f"{base}/items?status=errored&tag=x&target=0", headers=world.owner)
    assert none.json()["items"] == []
    assert (await client.get(f"{base}/items?cursor=bad", headers=world.owner)).status_code == 422

    document = await db_session.get(Document, world.doc_id)
    assert document is not None
    document.status = DocumentStatus.deleted.value
    await db_session.commit()
    hidden = (await client.get(f"{base}/items", headers=world.owner)).json()["items"][0]
    assert hidden["answer_restricted"] is True
    assert hidden["result"]["generated_answer"] is None
    for key in ("selected_chunks", "retrieved_chunks"):
        assert "text_snippet" not in hidden["result"]["details"][key][0]
        assert hidden["result"]["details"][key][0]["filename"] == "policy.pdf"
    detail = (await client.get(base, headers=world.owner)).json()
    assert detail["results"]["items"][0]["generated_answer"] is None
    assert "text_snippet" not in json.dumps(detail["results"])
    for fmt in ("json", "csv"):
        export = await client.get(f"{base}/export?format={fmt}", headers=world.viewer)
        assert export.status_code == 200, export.text
        assert "text_snippet" not in export.text
    rows = list(csv.DictReader(io.StringIO(export.text)))
    assert len(rows) == 3 and {row["answer_restricted"] for row in rows} == {"True"}
    for path in ("", "/items", "/export", "/comparison", "/comparison/items"):
        response = await client.get(f"{base}{path}", headers=world.stranger)
        assert response.status_code == 404, path


async def test_export_escapes_formulas_and_streams_all_batches(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.interfaces.http import evaluation_run_items

    monkeypatch.setattr(evaluation_run_items, "_EXPORT_BATCH", 2)
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    base = f"{BASE}/runs/{world.run_id}"
    item = (await _items(db_session, world.run_id))[0]
    from app.models.evaluation import EvaluationQuestion

    question = await db_session.get(EvaluationQuestion, item.evaluation_question_id)
    assert question is not None
    question.question = "=HYPERLINK(1)"
    await db_session.commit()
    text = (await client.get(f"{base}/export", headers=world.owner)).text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 3 and "'=HYPERLINK(1)" in {row["question"] for row in rows}
    body = (await client.get(f"{base}/export?format=json", headers=world.owner)).json()
    assert len(body) == 3 and body[0]["details"]


async def test_cancel_retry_and_rerun(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    base = f"{BASE}/runs/{world.run_id}"
    for path in ("cancel", "retry", "rerun"):
        assert (await client.post(f"{base}/{path}", headers=world.stranger)).status_code == 404
        assert (await client.post(f"{base}/{path}", headers=world.viewer)).status_code == 403
    early = await client.post(f"{base}/retry", headers=world.owner)
    assert early.status_code == 409

    cancelled = await client.post(f"{base}/cancel", headers=world.owner)
    assert cancelled.json()["status"] == "cancelled"
    repeat = await client.post(f"{base}/cancel", headers=world.owner)
    assert repeat.json()["status"] == "cancelled"
    nothing = await client.post(f"{base}/retry", headers=world.owner)
    assert nothing.json()["error"]["code"] == "nothing_to_retry"

    again = await client.post(f"{base}/rerun", headers=world.owner)
    assert again.status_code == 202, again.text
    new_id = again.json()["evaluation_run_id"]
    new = await _run(db_session, new_id)
    assert str(new.parent_run_id) == world.run_id and world.enqueued == [new_id]
    assert (await _start(new_id))["status"] == "completed"
    assert (await _run(db_session, new_id)).status == "completed"

    item = (await _items(db_session, new_id))[0]
    item.status = "errored"
    await db_session.commit()
    retried = await client.post(f"{BASE}/runs/{new_id}/retry", headers=world.owner)
    assert retried.status_code == 202, retried.text
    run = await _run(db_session, new_id)
    assert (run.status, run.outcome) == ("queued", None)
    await db_session.refresh(item)
    assert item.status == "pending"
    assert (await _start(new_id))["status"] == "completed"
    await db_session.refresh(item)
    assert item.status == "scored"

    # A running run is only asked to stop: its worker settles it.
    another = await client.post(f"{BASE}/runs/{new_id}/rerun", headers=world.owner)
    running = await _run(db_session, another.json()["evaluation_run_id"])
    running.status = "running"
    await db_session.commit()
    asked = await client.post(f"{BASE}/runs/{running.id}/cancel", headers=world.owner)
    assert asked.json()["status"] == "cancelling"


async def test_reference_review_and_comparison_routes(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    reference = f"/api/v1/evaluation-sets/{world.set_id}/reference-run"
    body = {"run_id": world.run_id}
    assert (await client.put(reference, headers=world.viewer, json=body)).status_code == 403
    assert (await client.put(reference, headers=world.stranger, json=body)).status_code == 404
    assert (await client.get(reference, headers=world.stranger)).status_code == 404
    unknown = await client.put(reference, headers=world.owner, json={"run_id": NONE_ID})
    assert unknown.status_code == 404
    pinned = await client.put(reference, headers=world.owner, json=body)
    assert pinned.json()["reference_run_id"] == world.run_id
    got = await client.get(reference, headers=world.viewer)
    assert got.json()["reference_run_id"] == world.run_id

    base = f"{BASE}/runs/{world.run_id}"
    compared = await client.get(f"{base}/comparison", headers=world.viewer)
    assert compared.status_code == 200 and compared.json()["regressions"] == []
    changes = await client.get(f"{base}/comparison/items", headers=world.viewer)
    assert changes.json()["items"] == []
    changed = await client.get(f"{base}/items?changed=any", headers=world.viewer)
    assert changed.json()["items"] == []
    missing = await client.get(f"{base}/comparison?reference_run_id={NONE_ID}", headers=world.owner)
    assert missing.status_code == 404

    item = (await _items(db_session, world.run_id))[0]
    url = f"{base}/items/{item.id}/review"
    review = {"metric": "faithfulness", "score": 0.0, "reason": "invented"}
    assert (await client.post(url, headers=world.viewer, json=review)).status_code == 403
    assert (await client.post(url, headers=world.stranger, json=review)).status_code == 404
    bad = await client.post(url, headers=world.owner, json={**review, "metric": "x"})
    assert bad.status_code == 422
    saved = await client.post(url, headers=world.owner, json=review)
    assert saved.status_code == 200, saved.text
    listed = (await client.get(f"{base}/items", headers=world.owner)).json()["items"]
    assert [r["reason"] for i in listed for r in i["reviews"]] == ["invented"]

    cleared = await client.put(reference, headers=world.owner, json={"run_id": None})
    assert cleared.json()["reference_run_id"] is None
    nothing = await client.get(f"{base}/comparison", headers=world.owner)
    assert nothing.status_code == 409


async def test_calibration_routes_are_for_owners_and_tenant_scoped(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    queued: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        evaluation_task_module.calibrate_evaluation_judge,
        "delay",
        lambda *args, **kwargs: queued.append(args),
    )
    url = f"{BASE}/calibration"
    assert (await client.get(url, headers=world.viewer)).status_code == 403
    status = await client.get(url, headers=world.owner)
    assert status.status_code == 200 and status.json()["verified"] is False
    assert (await client.post(f"{url}/run", headers=world.owner)).status_code == 422

    example = {"question": "q", "answer": "a", "human_scores": {"relevance": 1}}
    bad = await client.post(
        f"{url}/examples", headers=world.owner, json={**example, "human_scores": {"x": 1}}
    )
    assert bad.status_code == 422
    for _ in range(2):
        created = await client.post(f"{url}/examples", headers=world.owner, json=example)
        assert created.status_code == 201, created.text
    page = (await client.get(f"{url}/examples?limit=1", headers=world.owner)).json()
    after = page["next_after_id"]
    rest = (
        await client.get(f"{url}/examples?limit=1&after_id={after}", headers=world.owner)
    ).json()
    assert rest["next_after_id"] is None
    assert (await client.get(f"{url}/examples", headers=world.stranger)).json()["items"] == []
    one = page["items"][0]["example_id"]
    assert (await client.delete(f"{url}/examples/{one}", headers=world.stranger)).status_code == 404
    assert (await client.delete(f"{url}/examples/{one}", headers=world.owner)).status_code == 204
    started = await client.post(f"{url}/run", headers=world.owner)
    assert started.status_code == 202 and queued


async def test_service_account_may_run_but_not_review_and_reads_no_text(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    org = await db_session.get(Organization, world.org_id)
    assert org is not None
    admin = User(
        organization_id=org.id, external_auth_id=f"a-{uuid4().hex}", email=f"{uuid4().hex}@t.com"
    )
    db_session.add(admin)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=org.id, user_id=admin.id, role=OrganizationRole.owner.value
        )
    )
    await db_session.commit()
    token = await _svc_headers(client, admin, org, ["evaluations:run"])
    base = f"{BASE}/runs/{world.run_id}"
    items = await client.get(f"{base}/items", headers=token)
    assert items.status_code == 200, items.text
    assert items.json()["items"][0]["answer_restricted"] is True
    # The expected answer is dataset content; retrieved passages are not returned.
    assert "text_snippet" not in items.text
    assert (await client.post(f"{base}/rerun", headers=token)).status_code == 202
    item = (await _items(db_session, world.run_id))[0]
    review = {"metric": "relevance", "score": 1, "reason": "r"}
    denied = await client.post(f"{base}/items/{item.id}/review", headers=token, json=review)
    assert denied.status_code == 403
    assert (await client.get(f"{BASE}/calibration", headers=token)).status_code == 403
    assert UUID(world.run_id)
