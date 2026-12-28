"""Branch coverage for the apply step: follow-ups, rollback, transform and helper edges."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Column, MetaData, String, Table

from app.domains.portability.services.apply import (
    followups,
    fulltext,
    graph,
    rollback,
    tables,
    vectors,
    verify,
)
from app.domains.portability.services.apply.ids import IdMapper
from app.domains.portability.services.apply.transform import TableTransformer, _keep_member

ORG = uuid4()


class FakeSession:
    def __init__(self, user: Any = None, fail: bool = False) -> None:
        self.user = user
        self.fail = fail
        self.executed: list[Any] = []

    async def get(self, model: Any, key: Any) -> Any:
        return self.user

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.executed.append(args)

    async def commit(self) -> None:
        return None

    def info_set(self) -> None:  # pragma: no cover - never called
        return None


def factory(session: FakeSession) -> Any:
    @asynccontextmanager
    async def make() -> Any:
        yield session

    return make


async def test_queue_reembed_without_enqueue() -> None:
    assert await followups.queue_reembed(SimpleNamespace(enqueue=None), ORG, object()) == 0


async def test_set_password_emails_skip_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(followups, "bind_session_tenant", lambda *_: None)
    gone = SimpleNamespace(session_factory=factory(FakeSession(None)), email_service=object())
    assert await followups.send_set_password_emails(gone, ORG, [uuid4()]) == 0
    inactive = FakeSession(SimpleNamespace(is_active=False))
    env = SimpleNamespace(session_factory=factory(inactive), email_service=object())
    assert await followups.send_set_password_emails(env, ORG, [uuid4()]) == 0
    active = SimpleNamespace(is_active=True, id=uuid4(), email="a@b.c", display_name="A")
    env = SimpleNamespace(session_factory=factory(FakeSession(active)), email_service=object())
    # the issue() call fails against the fake session: counted, never raised
    assert await followups.send_set_password_emails(env, ORG, [active.id]) == 0


async def test_rebuild_fts_runs_on_postgres() -> None:
    session = FakeSession()
    session.get_bind = lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))  # type: ignore[attr-defined]
    chunks = Table(
        "c",
        MetaData(),
        Column("id", String),
        Column("fts_config", String),
        Column("text", String),
        Column("fts_vector", String),
    )
    assert await fulltext.rebuild_fts(session, chunks, ["x"]) is True  # type: ignore[arg-type]
    assert len(session.executed) == 1


async def test_delete_prefix_paginates(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = [
        {"Contents": [{"Key": "a"}], "IsTruncated": True, "NextContinuationToken": "t"},
        {"Contents": [{"Key": "b"}], "IsTruncated": False},
    ]
    seen: list[dict[str, Any]] = []

    class Client:
        def list_objects_v2(self, **kwargs: Any) -> Any:
            seen.append(kwargs)
            return pages[len(seen) - 1]

    async def delete(client: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(rollback.object_storage, "delete_object", delete)
    env = SimpleNamespace(storage_client=Client(), bucket="b")
    assert await rollback._delete_prefix(env, "p/") == 2  # type: ignore[arg-type]
    assert seen[1]["ContinuationToken"] == "t"


async def test_purge_without_backends() -> None:
    env = SimpleNamespace(
        storage_client=None,
        purge_collections=None,
        vector_collections=None,
        delete_points=None,
        graph_driver=None,
    )
    assert await rollback.purge_storage(env, ORG, []) == 0  # type: ignore[arg-type]
    assert await rollback.purge_vectors(env, ORG) == 0  # type: ignore[arg-type]
    assert await rollback.purge_graph(env, ORG) == 0  # type: ignore[arg-type]


async def test_set_point_ids_empty_and_tables_last_key() -> None:
    assert await vectors._set_point_ids(SimpleNamespace(), []) is None  # type: ignore[arg-type]
    table = Table("t", MetaData(), Column("id", String, primary_key=True))
    assert tables._last_key(table, []) is None


async def test_load_vectors_requires_a_store() -> None:
    run = SimpleNamespace(env=SimpleNamespace(upsert_points=None, vector_collections=None))
    with pytest.raises(vectors.VectorStoreUnavailable):
        await vectors.load_vectors(run, object())  # type: ignore[arg-type]


def test_graph_map_value_lists_and_dicts() -> None:
    run = SimpleNamespace(ids=IdMapper("preserve", ORG, {}))
    assert graph.map_value(run, {"a": ["x", 3]}) == {"a": ["x", 3]}  # type: ignore[arg-type]


def test_unmapped_member_and_user_columns() -> None:
    ctx = SimpleNamespace(
        dropped_users=set(), ids=IdMapper("preserve", ORG, {}), seen_members=set()
    )
    assert _keep_member({"user_id": str(uuid4())}, ctx) is False  # type: ignore[arg-type]
    holder = SimpleNamespace(ctx=SimpleNamespace(ids=ctx.ids, fallback_user=uuid4()))
    out = SimpleNamespace(unmapped_users=0)
    nullable = SimpleNamespace(nullable=True)
    required = SimpleNamespace(nullable=False)
    handle = TableTransformer._user_handler(holder, nullable)  # type: ignore[arg-type]
    assert handle(str(uuid4()), {}, out) is None
    handle = TableTransformer._user_handler(holder, required)  # type: ignore[arg-type]
    assert handle(str(uuid4()), {}, out) == holder.ctx.fallback_user and out.unmapped_users == 2


async def test_verify_rows_skips_unimported_tables() -> None:
    run = SimpleNamespace(transformers={"users": 1, "organizations": 1})
    out = verify.Verification()
    await verify._rows(run, out)  # type: ignore[arg-type]
    assert out.checked == {}
