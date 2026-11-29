"""Scripted-connection coverage of ``app.db.partition_migration`` (no PostgreSQL needed).

The real SQL runs in ``test_partitioning_pg.py``; here a fake engine answers each statement
by a keyword so the control flow of inspect/create/backfill/swap/verify is asserted.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

from app.db import partition_migration as pm

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
TABLE = "events"
Responder = Callable[[str, dict[str, Any]], list[Any]]


class _Row(tuple):  # type: ignore[type-arg]
    @property
    def _mapping(self) -> dict[str, Any]:
        return dict(zip(self._keys, self, strict=False))

    _keys: tuple[str, ...] = ()


def _policy_row() -> _Row:
    row = _Row(("tenant", "PERMISSIVE", ["public"], "ALL", "(org = 1)", None))
    row._keys = ("policyname", "permissive", "roles", "cmd", "qual", "with_check")
    return row


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows

    def scalar_one(self) -> Any:
        return self._rows[0]


class FakeConn:
    def __init__(self, responder: Responder) -> None:
        self.responder = responder
        self.statements: list[str] = []
        self.params: list[dict[str, Any]] = []
        self.isolation: str | None = None
        self.rolled_back = False

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        self.params.append(params or {})
        return _Result(self.responder(sql, params or {}))

    async def rollback(self) -> None:
        self.rolled_back = True

    async def execution_options(self, **kwargs: Any) -> FakeConn:
        self.isolation = kwargs.get("isolation_level")
        return self


class FakeEngine:
    def __init__(self, *conns: FakeConn) -> None:
        self._conns = list(conns)
        self.used: list[FakeConn] = []

    def _next(self) -> FakeConn:
        conn = self._conns.pop(0)
        self.used.append(conn)
        return conn

    def connect(self) -> Any:
        conn = self._next()

        @asynccontextmanager
        async def ctx() -> Any:
            yield conn

        return ctx()

    begin = connect


def _inspect_rows(sql: str, *, columns: list[str] | None = None, fks: bool = False) -> list[Any]:
    if "pg_attribute" in sql:
        return [(c,) for c in (columns or ["id", "created_at", "updated_at", "name"])]
    if "pg_get_indexdef" in sql:
        return [
            (
                "events_pkey",
                "CREATE UNIQUE INDEX events_pkey ON public.events USING btree (id)",
                True,
                True,
            ),
            ("ix_name", "CREATE INDEX ix_name ON public.events USING btree (name)", False, False),
            ("weird", "not an index definition", False, False),
        ]
    if "contype = 'p'" in sql:
        return [("events_pkey",)]
    if "pg_get_constraintdef" in sql:
        return [("fk_org", "FOREIGN KEY (org) REFERENCES orgs(id)")]
    if "confrelid" in sql:
        return [("other", "fk_other")] if fks else []
    if "pg_policies" in sql:
        return [_policy_row()]
    if "relrowsecurity" in sql:
        return [(True, False, -1)]
    if "role_table_grants" in sql:
        return [("app_role", "SELECT")]
    if "min(created_at)" in sql:
        return [(datetime(2026, 9, 3, tzinfo=UTC), datetime(2026, 10, 9, tzinfo=UTC))]
    raise AssertionError(sql)


async def test_inspect_table_collects_catalog_state() -> None:
    conn = FakeConn(lambda sql, params: _inspect_rows(sql))
    info = await pm.inspect_table(cast(Any, conn), TABLE)
    assert info.columns == ["id", "created_at", "updated_at", "name"]
    assert info.primary_key == "events_pkey"
    assert [i.name for i in info.indexes] == ["events_pkey", "ix_name", "weird"]
    assert info.indexes[0].primary and info.indexes[0].unique
    assert info.outbound_fks == [("fk_org", "FOREIGN KEY (org) REFERENCES orgs(id)")]
    assert info.inbound_fks == []
    assert info.policies[0]["policyname"] == "tenant"
    assert info.rls_enabled is True and info.rls_forced is False
    assert info.estimated_rows == 0  # negative planner estimates clamp to zero
    assert info.grants == [("app_role", "SELECT")]
    assert info.min_created_at == datetime(2026, 9, 3, tzinfo=UTC)
    assert info.max_created_at == datetime(2026, 10, 9, tzinfo=UTC)
    assert info.blockers == []


async def test_inspect_table_without_created_at_or_pk_reports_blockers() -> None:
    def responder(sql: str, params: dict[str, Any]) -> list[Any]:
        if "contype = 'p'" in sql:
            return []
        return _inspect_rows(sql, columns=["name"], fks=True)

    conn = FakeConn(responder)
    info = await pm.inspect_table(cast(Any, conn), TABLE)
    assert info.primary_key is None
    assert info.min_created_at is None and info.max_created_at is None
    assert not any("min(created_at)" in s for s in conn.statements)
    assert info.blockers == [
        "missing column id",
        "missing column created_at",
        "foreign key fk_other on other references events",
    ]


def test_index_sql_ignores_unparseable_definitions() -> None:
    assert pm._index_sql(pm.IndexInfo("weird", "nope", False, False), "t_sh") is None
    sql = pm._index_sql(
        pm.IndexInfo(
            "ix", "CREATE UNIQUE INDEX ix ON public.t USING btree (a, created_at)", True, False
        ),
        "t_partitioned",
    )
    assert sql is not None and sql.startswith('CREATE UNIQUE INDEX "ix_sh" ON "t_partitioned"')


async def test_create_shadow_runs_ddl_then_cursor_index_autocommit() -> None:
    clock = datetime(2026, 11, 28, 11, tzinfo=UTC)

    def responder(sql: str, params: dict[str, Any]) -> list[Any]:
        if "SELECT now()" in sql:
            return [clock]
        if sql.startswith(("CREATE", "ALTER", "GRANT", "COMMENT")):
            return []
        return _inspect_rows(sql)

    begin_conn, index_conn = FakeConn(responder), FakeConn(responder)
    engine = FakeEngine(begin_conn, index_conn)
    statements = await pm.create_shadow(cast(Any, engine), TABLE, now=NOW)

    assert statements[-1] == pm.cursor_index_sql(TABLE)
    assert statements[0].startswith('CREATE TABLE "events_partitioned"')
    assert any(f"since={clock.isoformat()}" in s for s in statements)
    # The unparseable index is skipped and the primary key is rebuilt on the shadow.
    assert not any("weird" in s for s in statements)
    assert any('CREATE INDEX "ix_name_sh"' in s for s in statements)
    assert any("CREATE POLICY" in s and "TO PUBLIC" in s for s in statements)
    assert begin_conn.statements[-len(statements) + 1 :][0] == statements[0]
    assert index_conn.isolation == "AUTOCOMMIT"
    assert index_conn.statements == [pm.cursor_index_sql(TABLE)]


async def test_shadow_cursor_and_since_marker() -> None:
    newest = (datetime(2026, 10, 1, tzinfo=UTC), "row-9")
    assert await pm._shadow_cursor(cast(Any, FakeConn(lambda s, p: [newest])), TABLE) == newest
    assert await pm._shadow_cursor(cast(Any, FakeConn(lambda s, p: [])), TABLE) is None

    marker = datetime(2026, 11, 1, 8, tzinfo=UTC)
    comment = f"{pm.SHADOW_COMMENT_PREFIX}{marker.isoformat()}"
    assert await pm._shadow_since(cast(Any, FakeConn(lambda s, p: [(comment,)])), TABLE) == marker
    for rows in ([], [(None,)], [("something else",)]):
        with pytest.raises(pm.PartitionMigrationError, match="no shadow marker"):
            await pm._shadow_since(cast(Any, FakeConn(lambda s, p, r=rows: r)), TABLE)


def _backfill_responder(batches: list[int]) -> Responder:
    pending = list(batches)

    def responder(sql: str, params: dict[str, Any]) -> list[Any]:
        if "ORDER BY created_at DESC, id DESC LIMIT 1" in sql and "ins AS" not in sql:
            return []  # empty shadow
        if "ins AS" in sql:
            if not pending:
                return []
            count = pending.pop(0)
            return [(datetime(2026, 9, 1, tzinfo=UTC), f"id{count}", count)]
        return _inspect_rows(sql)

    return responder


async def test_backfill_rejects_bad_batch_size() -> None:
    with pytest.raises(ValueError, match="batch_size"):
        await pm.backfill(cast(Any, FakeEngine()), TABLE, batch_size=0)


async def test_backfill_copies_until_a_short_batch() -> None:
    # The same scripted responder must serve the read connection and every batch connection.
    responder = _backfill_responder([2, 1])
    engine = FakeEngine(*(FakeConn(responder) for _ in range(3)))
    result = await pm.backfill(cast(Any, engine), TABLE, batch_size=2)
    assert (result.rows_copied, result.batches, result.complete) == (3, 2, True)
    assert engine.used[0].rolled_back
    # The second batch resumes from the first batch's cursor.
    assert engine.used[2].params[-1]["last_id"] == "id2"


async def test_backfill_stops_on_empty_batch_and_honours_max_batches() -> None:
    engine = FakeEngine(*(FakeConn(_backfill_responder([])) for _ in range(2)))
    result = await pm.backfill(cast(Any, engine), TABLE, batch_size=5)
    assert (result.rows_copied, result.batches, result.complete) == (0, 0, True)

    responder = _backfill_responder([5, 5, 5])
    engine = FakeEngine(*(FakeConn(responder) for _ in range(3)))
    limited = await pm.backfill(cast(Any, engine), TABLE, batch_size=5, max_batches=2)
    assert (limited.rows_copied, limited.batches, limited.complete) == (10, 2, False)


def _swap_responder(
    *,
    cursor: tuple[Any, Any] | None,
    counts: tuple[int, int] = (3, 3),
    columns: list[str] | None = None,
    fks: bool = False,
    marker: datetime | None = None,
) -> Responder:
    since = marker or datetime(2026, 11, 20, tzinfo=UTC)

    def responder(sql: str, params: dict[str, Any]) -> list[Any]:
        if "obj_description" in sql:
            return [(f"{pm.SHADOW_COMMENT_PREFIX}{since.isoformat()}",)]
        if 'FROM "events_partitioned" ORDER BY created_at DESC' in sql:
            return [cursor] if cursor else []
        if "SELECT (SELECT count(*)" in sql:
            return [counts]
        if sql.startswith(("SET", "LOCK", "WITH", "INSERT", "ALTER", "COMMENT")):
            return []
        if "lock_timeout" in sql:
            return []
        return _inspect_rows(sql, columns=columns, fks=fks)

    return responder


async def test_swap_copies_delta_and_renames() -> None:
    since = datetime(2026, 11, 20, tzinfo=UTC)
    conn = FakeConn(_swap_responder(cursor=(datetime(2026, 11, 1, tzinfo=UTC), "id7")))
    legacy = await pm.swap(cast(Any, FakeEngine(conn)), TABLE, now=NOW)

    assert legacy == pm.legacy_name(TABLE, NOW)
    joined = "\n".join(conn.statements)
    assert "ACCESS EXCLUSIVE MODE" in joined
    assert "ON CONFLICT (id, created_at) DO UPDATE SET" in joined
    update_params = next(
        p for s, p in zip(conn.statements, conn.params, strict=True) if "updated_at >=" in s
    )
    assert update_params["since"] == since - pm.UPDATE_MARGIN
    resume = next(p for p in conn.params if p.get("last_id") == "id7")
    assert resume["batch_size"] is None
    assert conn.statements[-1].startswith('COMMENT ON TABLE "events" IS NULL')
    assert any(
        s.startswith('ALTER TABLE "events" RENAME TO "events_legacy_202611"')
        for s in conn.statements
    )


async def test_swap_with_empty_shadow_and_no_updated_at() -> None:
    conn = FakeConn(_swap_responder(cursor=None, columns=["id", "created_at", "name"]))
    await pm.swap(cast(Any, FakeEngine(conn)), TABLE, now=NOW)
    assert not any("updated_at >=" in s for s in conn.statements)
    first_batch = [p for p in conn.params if p == {"batch_size": None}]
    assert first_batch  # full copy, not resumed from a cursor


async def test_swap_refuses_blockers_and_count_mismatch() -> None:
    blocked = FakeConn(_swap_responder(cursor=None, fks=True))
    with pytest.raises(pm.PartitionMigrationError, match="foreign key fk_other"):
        await pm.swap(cast(Any, FakeEngine(blocked)), TABLE, now=NOW)
    assert not any("LOCK TABLE" in s for s in blocked.statements)

    mismatch = FakeConn(_swap_responder(cursor=None, counts=(5, 4)))
    with pytest.raises(pm.PartitionMigrationError, match="row counts differ"):
        await pm.swap(cast(Any, FakeEngine(mismatch)), TABLE, now=NOW)
    assert not any("RENAME TO" in s for s in mismatch.statements)


async def test_month_checksums_and_verify() -> None:
    def table_rows(sql: str) -> list[Any]:
        if '"events"' in sql:
            return [("2026-09", 3, "aa"), ("2026-10", 2, "bb")]
        return [("2026-09", 3, "aa"), ("2026-10", 2, "zz"), ("2026-11", 1, "cc")]

    conn = FakeConn(lambda sql, params: table_rows(sql))
    assert await pm.month_checksums(cast(Any, conn), TABLE) == {
        "2026-09": (3, "aa"),
        "2026-10": (2, "bb"),
    }
    engine = FakeEngine(conn)
    assert await pm.verify(cast(Any, engine), TABLE, "events_legacy") == ["2026-10", "2026-11"]
    assert timedelta(hours=1) == pm.UPDATE_MARGIN
