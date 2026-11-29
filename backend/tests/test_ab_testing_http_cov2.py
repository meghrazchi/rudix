from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.domains.ab_testing.repositories.ab_testing import AbTestingRepository
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from tests.test_ab_testing_http_cov import BASE, _create, _eval_set

pytest_plugins = ["tests.cov_http_helpers"]


@pytest.mark.asyncio
async def test_finalize_pulls_metrics_from_linked_evaluation_runs(
    client, admin_h, db, org, admin_user
):
    exp = await _create(client, admin_h, db, org, admin_user)
    eid = exp["id"]
    variant = await client.post(f"{BASE}/{eid}/variants", json={"label": "A"}, headers=admin_h)
    assert variant.status_code == 201

    repo = AbTestingRepository()
    stored = await repo.get_experiment(db, experiment_id=UUID(eid), organization_id=org.id)
    assert stored is not None
    eval_set = await _eval_set(db, org)
    eval_repo = EvaluationRepository()
    eval_run = await eval_repo.create_evaluation_run(
        db,
        evaluation_set_id=eval_set.id,
        status="completed",
        config={"metrics_summary": {"retrieval_hit_rate": 0.75}},
    )
    run = await repo.create_experiment_run(
        db,
        experiment_id=stored.id,
        status="running",
        triggered_by_id=None,
        started_at=datetime.now(UTC),
    )
    for v in stored.variants:
        await repo.create_variant_run(
            db,
            experiment_run_id=run.id,
            variant_id=v.id,
            evaluation_run_id=eval_run.id,
            status="running",
        )
    run_id = str(run.id)
    await db.commit()
    db.expire_all()

    fin = await client.post(f"{BASE}/{eid}/runs/{run_id}/finalize", headers=admin_h)
    assert fin.status_code == 200, fin.text
    body = fin.json()
    assert body["status"] == "completed"
    (summary,) = body["variant_summaries"]
    assert summary["variant_label"] == "A"
    assert summary["metrics_summary"]["retrieval_hit_rate"] == 0.75
    assert summary["status"] == "completed"
