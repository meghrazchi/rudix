# ruff: noqa: I001
"""Joining or leaving a covered collection scans the document again (1.9.0, R19-06)."""

from tests.cov_http3_support import seed_org, seed_user

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, membership, rescan
from app.core.config import settings
from app.models.ai_content import DataScanRun
from app.models.enums import OrganizationRole
from app.models.outbox import OutboxMessage
from tests.ai_content_support import SSN_TEXT
from tests.ai_scan_support import (  # noqa: F401  (fixture)
    add_chunks,
    fresh_document,
    make_detector,
    make_policy,
    scan_on,
)
from tests.ai_security_support import factory_of, make_collection, make_document

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/collections"
RULES = {"logic": "and", "conditions": [{"field": "file_type", "operator": "eq", "value": "txt"}]}


class World:
    def __init__(self, session: AsyncSession, client: AsyncClient) -> None:
        self.session, self.client = session, client

    async def build(self, documents: int = 1) -> None:
        session = self.session
        self.org = await seed_org(session)
        self.user, self.headers = await seed_user(session, self.org, OrganizationRole.owner)
        self.collection = await make_collection(session, self.org, self.user)
        self.other = await make_collection(session, self.org, self.user)
        self.documents = [
            (await make_document(session, self.org, self.user)).id for _ in range(documents)
        ]
        self.policy = await make_policy(
            session,
            self.org.id,
            [await make_detector(session, self.org.id)],
            "restrict_from_ai",
            scope="collections",
            collection_ids=[str(self.collection.id)],
        )
        await session.commit()

    async def queued(self) -> list[str]:
        rows = await self.session.scalars(
            select(OutboxMessage).where(OutboxMessage.task_name == rescan.DOCUMENT_TASK)
        )
        return sorted(row.kwargs["document_id"] for row in rows)

    async def restricted(self, document_id: UUID) -> bool:
        """After the queued scan ran."""
        factory = factory_of(self.session)
        await rescan.rescan_document(self.org.id, document_id, session_factory=factory)
        return (await fresh_document(self.session, document_id)).restricted_from_ai


@pytest.fixture
def world(db_session: AsyncSession, cov_client: AsyncClient) -> World:
    return World(db_session, cov_client)


async def test_adding_and_removing_a_document(
    world: World,
    scan_on: None,  # noqa: F811
) -> None:
    await world.build()
    (target,) = world.documents
    document = await fresh_document(world.session, target)
    await add_chunks(world.session, document, [SSN_TEXT])
    await world.session.commit()
    url = f"{BASE}/{world.collection.id}/documents"
    added = await world.client.post(url, headers=world.headers, json={"document_id": str(target)})
    assert added.status_code == 201, added.text
    assert await world.queued() == [str(target)]
    assert await world.restricted(target)
    again = await world.client.post(url, headers=world.headers, json={"document_id": str(target)})
    assert again.status_code == 201 and len(await world.queued()) == 1, "nothing changed"
    removed = await world.client.delete(f"{url}/{target}", headers=world.headers)
    assert removed.status_code == 204 and len(await world.queued()) == 2
    assert not await world.restricted(target)

    chosen = await world.client.put(
        f"/api/v1/documents/{target}/collections",
        headers=world.headers,
        json={"collection_ids": [str(world.collection.id)]},
    )
    assert chosen.status_code == 200, chosen.text
    assert len(await world.queued()) == 3 and await world.restricted(target)


async def test_a_dynamic_rule_queues_only_what_changed(
    world: World,
    scan_on: None,  # noqa: F811
) -> None:
    await world.build(documents=2)
    for collection, expected in ((world.other, 0), (world.collection, 2), (world.collection, 2)):
        done = await world.client.put(
            f"{BASE}/{collection.id}/rules", headers=world.headers, json={"rule_schema": RULES}
        )
        assert done.status_code == 200 and done.json()["matched_count"] == 2
        assert len(await world.queued()) == expected
    assert await world.queued() == sorted(map(str, world.documents))


async def test_a_large_change_starts_one_rescan(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    scan_on: None,  # noqa: F811
) -> None:
    monkeypatch.setattr(membership, "_MAX_SINGLE", 1)
    await world.build(documents=3)
    done = await world.client.put(
        f"{BASE}/{world.collection.id}/rules", headers=world.headers, json={"rule_schema": RULES}
    )
    assert done.status_code == 200, done.text
    assert await world.queued() == []
    runs = list(await world.session.scalars(select(DataScanRun)))
    assert [(run.trigger, run.documents_total) for run in runs] == [("policy_changed", 3)]


@pytest.mark.parametrize("reason", ["flag", "scope", "disabled"])
async def test_nothing_is_queued_when_no_policy_covers_collections(
    world: World, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", reason != "flag")
    await world.build()
    values: dict[str, Any] = {"scope": {"scope": "all"}, "disabled": {"enabled": False}}
    for name, value in values.get(reason, {}).items():
        setattr(world.policy, name, value)
    await world.session.commit()
    added = await world.client.post(
        f"{BASE}/{world.collection.id}/documents",
        headers=world.headers,
        json={"document_id": str(world.documents[0])},
    )
    assert added.status_code == 201
    assert await world.queued() == []
    gate.forget_all()
