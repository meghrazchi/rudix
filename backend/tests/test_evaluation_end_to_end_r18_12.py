"""The whole run through the API with recorded provider replies and no network (R18-12)."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

import socket
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_run_api_r18_09 import BASE, _world
from test_quality_gate_service_account import client  # noqa: F401  (fixture)

from app.models.evaluation_judge import EvaluationJudgeCache
from app.workers import evaluation_tasks
from tests.evaluation_judge_support import ScriptedJudge, reply
from tests.evaluation_pinned_support import _items, _start

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]
METRICS = {"faithfulness": True, "correctness": True, "answer_relevance": True}


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every outgoing connection is recorded and refused."""
    attempts: list[Any] = []

    def refuse(self: socket.socket, address: Any) -> None:
        attempts.append(address)
        raise OSError("network is disabled in this test")

    def no_dns(host: Any, *args: Any, **kwargs: Any) -> Any:
        attempts.append(host)
        raise OSError("network is disabled in this test")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    return attempts


async def test_publish_run_read_export_pin_and_compare(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    no_network: list[Any],
) -> None:
    world = await _world(db_session, monkeypatch)
    recorded = {"score": 1.0}
    judge = ScriptedJudge(lambda request: reply(recorded["score"], [recorded["score"] == 1.0]))
    monkeypatch.setattr(evaluation_tasks, "default_provider_factory", judge)

    async def run_once(label: str) -> str:
        started = await client.post(
            f"{BASE}/run",
            headers={**world.owner, "Idempotency-Key": f"e2e-{label}"},
            json={
                "evaluation_set_id": world.set_id,
                "config": {"run_name": label, "metric_options": METRICS},
            },
        )
        assert started.status_code == 202, started.text
        run_id = str(started.json()["evaluation_run_id"])
        assert world.enqueued[-1] == run_id
        assert (await _start(run_id))["status"] == "completed"
        return run_id

    assert (await _start(world.run_id))["status"] == "completed"  # the seeded run
    first = await run_once("baseline")
    detail = (await client.get(f"{BASE}/runs/{first}", headers=world.owner)).json()
    assert (detail["engine"], detail["outcome"]) == ("v2", "passed")
    assert detail["progress"]["items_done"] == detail["progress"]["items_total"] == 3
    assert detail["summary"]["judge"]["items_judged"] == 3
    assert detail["totals"]["input_tokens"] > 0

    items = (await client.get(f"{BASE}/runs/{first}/items", headers=world.owner)).json()["items"]
    assert [item["status"] for item in items] == ["scored"] * 3
    assert items[0]["result"]["details"]["judge"]["metrics"]["faithfulness"]["score"] == 1.0
    export = await client.get(f"{BASE}/runs/{first}/export?format=json", headers=world.owner)
    assert export.status_code == 200 and len(export.json()) == 3

    pinned = await client.put(
        f"/api/v1/evaluation-sets/{world.set_id}/reference-run",
        headers=world.owner,
        json={"run_id": first},
    )
    assert pinned.status_code == 200, pinned.text
    # The second run's judge replies are worse: the comparison says so.
    recorded["score"] = 0.0
    await db_session.execute(delete(EvaluationJudgeCache))
    await db_session.commit()
    second = await run_once("candidate")
    compared = await client.get(f"{BASE}/runs/{second}/comparison", headers=world.owner)
    assert compared.status_code == 200, compared.text
    assert compared.json()["reference_run_id"] == first and compared.json()["comparable"]
    assert compared.json()["metrics"]["judge.faithfulness"]["difference"] == -1.0

    # Read before the stranger's requests: they leave their tenant on the shared test session.
    item = (await _items(db_session, first))[0]
    # Another organization reads none of it, and cannot use it as a reference.
    stranger_paths = ("", "/items", "/export", "/comparison", "/comparison/items")
    for run_id in (first, second):
        for path in stranger_paths:
            response = await client.get(f"{BASE}/runs/{run_id}{path}", headers=world.stranger)
            assert response.status_code == 404, path
    review = {"metric": "faithfulness", "score": 1.0, "reason": "x"}
    foreign = await client.post(
        f"{BASE}/runs/{second}/items/{item.id}/review", headers=world.owner, json=review
    )
    assert foreign.status_code == 404
    unknown = await client.get(
        f"{BASE}/runs/{second}/comparison?reference_run_id={uuid4()}", headers=world.owner
    )
    assert unknown.status_code == 404
    assert no_network == []
