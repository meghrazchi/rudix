"""Edge cases of the tenant guard: coercion, unbound strict sessions, PostgreSQL hooks."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import RlsEnforcement, settings
from app.db import tenant_context as tc
from app.models.document import Document


def test_coerce_uuid_handles_blank_and_invalid_strings() -> None:
    org = uuid4()
    assert tc._coerce_uuid(org) is org
    assert tc._coerce_uuid(f"  {org}  ") == org
    assert tc._coerce_uuid("   ") is None
    assert tc._coerce_uuid("not-a-uuid") is None
    assert tc._coerce_uuid(None) is None


def test_tenant_scoped_session_requires_a_valid_organization() -> None:
    info: dict[str, Any] = {}
    with pytest.raises(ValueError, match="tenant_scoped_session"):
        with tc.tenant_scoped_session(SimpleNamespace(info=info), "nope"):
            pass
    assert info == {}  # nothing was bound before the failure


def test_tenant_scoped_session_restores_previous_binding() -> None:
    outer, inner = uuid4(), uuid4()
    info: dict[str, Any] = {"organization_id": outer, "enforce_tenant_guard": False}
    session = SimpleNamespace(info=info)
    with tc.tenant_scoped_session(session, inner) as bound:
        assert bound == inner
        assert info["organization_id"] == inner and info["enforce_tenant_guard"] is True
        assert tc.get_current_tenant_id() == inner
    assert info["organization_id"] == outer and info["enforce_tenant_guard"] is False


def test_is_tenant_scoped_entity_rejects_non_classes_and_exempt_models() -> None:
    assert tc._is_tenant_scoped_entity(Document) is True
    assert tc._is_tenant_scoped_entity(Document(organization_id=uuid4())) is False
    assert tc._is_tenant_scoped_entity("Document") is False
    assert tc._is_tenant_scoped_entity(object) is False  # no organization_id / mapper


async def test_strict_select_without_a_bound_tenant_is_refused(db_session: Any) -> None:
    tc.install_sqlalchemy_tenant_guard()
    db_session.info["enforce_tenant_guard"] = True
    db_session.info.pop("organization_id", None)
    token = tc._CURRENT_TENANT_ID.set(None)
    try:
        with pytest.raises(tc.TenantIsolationError, match="no organization_id is bound"):
            await db_session.execute(select(Document))
    finally:
        tc._CURRENT_TENANT_ID.reset(token)
        db_session.info.pop("enforce_tenant_guard", None)


def test_before_flush_guard_without_tenant_is_refused() -> None:
    session = SimpleNamespace(info={"enforce_tenant_guard": True}, new=[], dirty=[], deleted=[])
    with pytest.raises(tc.TenantIsolationError, match="ORM flush"):
        tc._on_before_flush(session, None, None)  # type: ignore[arg-type]
    # Guard off: nothing is checked even when the session is unbound.
    tc._on_before_flush(SimpleNamespace(info={}, new=[], dirty=[], deleted=[]), None, None)  # type: ignore[arg-type]


def test_before_flush_stamps_new_rows_and_blocks_foreign_deletes() -> None:
    tenant = uuid4()
    unstamped = Document(organization_id=None)
    session = SimpleNamespace(
        info={"enforce_tenant_guard": True, "organization_id": tenant},
        new=[unstamped],
        dirty=[],
        deleted=[],
    )
    tc._on_before_flush(session, None, None)  # type: ignore[arg-type]
    assert unstamped.organization_id == tenant

    foreign = Document(organization_id=uuid4())
    session.deleted = [foreign, SimpleNamespace()]
    with pytest.raises(tc.TenantIsolationError, match="Cross-tenant delete blocked"):
        tc._on_before_flush(session, None, None)  # type: ignore[arg-type]

    # A dirty row that already has no tenant and is not new is treated as foreign.
    stale = Document(organization_id=None)
    session.deleted = []
    session.dirty = [stale]
    with pytest.raises(tc.TenantIsolationError, match="Cross-tenant write blocked"):
        tc._on_before_flush(session, None, None)  # type: ignore[arg-type]


class _FakePgConnection:
    def __init__(self, dialect: str = "postgresql") -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self.executed: list[tuple[str, dict[str, str]]] = []

    def execute(self, statement: Any, params: dict[str, str]) -> None:
        self.executed.append((str(statement), params))


def test_after_begin_runs_session_context_only_on_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "db_pgbouncer_mode", False)
    monkeypatch.setattr(tc, "effective_rls_mode", lambda: RlsEnforcement.strict)
    org = uuid4()
    session = SimpleNamespace(info={"organization_id": org})

    pg = _FakePgConnection()
    tc._on_after_begin(session, SimpleNamespace(nested=False), pg)  # type: ignore[arg-type]
    assert len(pg.executed) == 1
    sql, params = pg.executed[0]
    assert sql.startswith(tc.SESSION_CONTEXT_MARKER) and "app.current_organization_id" in sql
    assert params["org"] == str(org) and params["mode"] == "strict"

    nested = _FakePgConnection()
    tc._on_after_begin(session, SimpleNamespace(nested=True), nested)  # type: ignore[arg-type]
    sqlite = _FakePgConnection("sqlite")
    tc._on_after_begin(session, SimpleNamespace(nested=False), sqlite)  # type: ignore[arg-type]
    assert nested.executed == [] and sqlite.executed == []

    # Mode off and nothing else to set: no statement at all.
    monkeypatch.setattr(tc, "effective_rls_mode", lambda: RlsEnforcement.off)
    quiet = _FakePgConnection()
    tc._on_after_begin(session, SimpleNamespace(nested=False), quiet)  # type: ignore[arg-type]
    assert quiet.executed == []


class _FakeAsyncSession:
    def __init__(self, connection: _FakePgAsync, *, in_tx: bool = True, org: Any = None) -> None:
        self._connection = connection
        self._in_tx = in_tx
        self.sync_session = SimpleNamespace(info={"organization_id": org})

    def in_transaction(self) -> bool:
        return self._in_tx

    async def connection(self) -> _FakePgAsync:
        return self._connection


class _FakePgAsync:
    def __init__(self, dialect: str = "postgresql") -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self.executed: list[tuple[str, dict[str, str]]] = []

    async def execute(self, statement: Any, params: dict[str, str]) -> None:
        self.executed.append((str(statement), params))


async def test_apply_tenant_context_on_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "db_pgbouncer_mode", False)
    monkeypatch.setattr(tc, "effective_rls_mode", lambda: RlsEnforcement.strict)
    org = uuid4()

    pg = _FakePgAsync()
    await tc.apply_tenant_context(_FakeAsyncSession(pg, org=org))  # type: ignore[arg-type]
    assert len(pg.executed) == 1
    assert pg.executed[0][1] == {"org": str(org), "mode": "strict"}

    idle = _FakePgAsync()
    await tc.apply_tenant_context(_FakeAsyncSession(idle, in_tx=False, org=org))  # type: ignore[arg-type]
    other = _FakePgAsync("mysql")
    await tc.apply_tenant_context(_FakeAsyncSession(other, org=org))  # type: ignore[arg-type]
    assert idle.executed == [] and other.executed == []

    monkeypatch.setattr(tc, "effective_rls_mode", lambda: RlsEnforcement.off)
    off = _FakePgAsync()
    await tc.apply_tenant_context(_FakeAsyncSession(off, org=org))  # type: ignore[arg-type]
    assert off.executed == []


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"is_select": True}, "select"),
        ({"is_insert": True}, "insert"),
        ({"is_update": True}, "update"),
        ({"is_delete": True}, "delete"),
        ({}, "other"),
    ],
)
def test_orm_operation_names(flags: dict[str, bool], expected: str) -> None:
    state = SimpleNamespace(is_select=False, is_insert=False, is_update=False, is_delete=False)
    for key, value in flags.items():
        setattr(state, key, value)
    assert tc._orm_operation(state) == expected  # type: ignore[arg-type]
