"""Unit tests of the export building blocks (R17-04, R17-05)."""

from __future__ import annotations

import asyncio
import io
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import (
    ARRAY,
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Time,
    Uuid,
    insert,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import export_job as ej
from app.domains.portability.archive import ArchiveError
from app.domains.portability.registry import Policy, RuleKind, Scope, TableEntry
from app.domains.portability.registry.model import ColumnRule, MembershipVia, ParentHop
from app.domains.portability.services.export import changes, columns, selection, snapshot, vectors
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.findings import Findings, StrictExportError
from app.domains.portability.services.export.graph import graph_driver, graph_value
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.passphrase import (
    PassphraseEnvelopeError,
    open_passphrase,
    seal_passphrase,
)
from app.domains.portability.services.export.progress import (
    ExportCancelled,
    Progress,
    ProgressTracker,
)
from app.domains.portability.services.export.relational import export_order
from tests.portability_export_support import MemorySink

# --------------------------------------------------------------------------- columns


@pytest.mark.parametrize(
    ("column_type", "kind"),
    [
        (Boolean(), "bool"),
        (Uuid(), "uuid"),
        (DateTime(), "datetime"),
        (Date(), "date"),
        (Time(), "time"),
        (Numeric(10, 2), "decimal"),
        (Float(), "float"),
        (LargeBinary(), "bytes"),
        (JSON(), "json"),
        (JSONB(), "json"),
        (Integer(), "int"),
        (BigInteger(), "int"),
        (String(10), "str"),
        (SAEnum("a", "b", name="e"), "str"),
        (TSVECTOR(), "json"),
        (ARRAY(Integer()), "json"),
    ],
)
def test_column_kind(column_type: Any, kind: str) -> None:
    assert columns.column_kind(Column("c", column_type)) == kind


def _table(*cols: Column[Any]) -> Table:
    return Table("scratch", MetaData(), Column("id", Uuid(), primary_key=True), *cols)


def _entry(**rules: ColumnRule) -> TableEntry:
    return TableEntry(
        table="scratch", scope=Scope.TENANT, policy=Policy.EXPORT, columns=dict(rules)
    )


def test_plan_applies_every_rule_kind() -> None:
    table = _table(
        Column("name", String(50)),
        Column("pw", String(50)),
        Column("derived", String(50)),
        Column("fresh", String(50)),
        Column("short", String(4)),
        Column("blob", JSON()),
        Column("api_secret", String(50)),
        Column("owner_id", Uuid()),
    )
    entry = _entry(
        pw=ColumnRule(RuleKind.REDACT),
        derived=ColumnRule(RuleKind.DROP, "derived value"),
        fresh=ColumnRule(RuleKind.REISSUE),
        short=ColumnRule(RuleKind.REDACT),
        blob=ColumnRule(RuleKind.REDACT),
        owner_id=ColumnRule(RuleKind.REMAP_USER),
    )
    plan = columns.build_plan(table, entry)
    assert plan.names == ("id", "name", "owner_id")
    assert plan.redacted == {"pw": "[redacted]", "short": "[red", "blob": {}}
    assert plan.omitted["derived"] == "derived value"
    assert plan.omitted["fresh"] == "reissue"
    assert "review" in plan.omitted["api_secret"]
    row = {"id": 1, "name": "n", "owner_id": 2, "pw": "SECRET", "derived": "x"}
    assert plan.shape(row) == {
        "id": 1,
        "name": "n",
        "owner_id": 2,
        "pw": "[redacted]",
        "short": "[red",
        "blob": {},
    }
    reasons = {(e.column, e.reason) for e in plan.exclusions()}
    assert ("pw", "replaced by a placeholder") in reasons and (
        "derived",
        "derived value",
    ) in reasons


def test_redacted_string_without_length_uses_the_full_placeholder() -> None:
    from sqlalchemy import Text

    plan = columns.build_plan(_table(Column("t", Text())), _entry(t=ColumnRule(RuleKind.REDACT)))
    assert plan.redacted == {"t": "[redacted]"}


# ------------------------------------------------------------------------- selection


def test_single_pk_requires_one_key() -> None:
    table = Table(
        "m",
        MetaData(),
        Column("a", Integer, primary_key=True),
        Column("b", Integer, primary_key=True),
    )
    with pytest.raises(selection.SelectionError):
        selection._single_pk(table)


def _patch_entries(monkeypatch: pytest.MonkeyPatch, entries: dict[str, TableEntry]) -> None:
    monkeypatch.setattr(selection, "get_entry", lambda name: entries[name])


def _tables() -> dict[str, Table]:
    meta = MetaData()
    return {
        "a": Table("a", meta, Column("id", Uuid(), primary_key=True)),
        "b": Table("b", meta, Column("id", Uuid(), primary_key=True), Column("a_id", Uuid())),
    }


def test_scope_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    tables = _tables()
    entries = {
        "a": TableEntry("a", Scope.TENANT, Policy.EXPORT),
        "b": TableEntry("b", Scope.TENANT_CHILD, Policy.EXPORT),
    }
    _patch_entries(monkeypatch, entries)
    options = ExportOptions()
    with pytest.raises(selection.SelectionError, match="no organization scope"):
        selection.scope_predicate("a", uuid4(), tables, options)
    with pytest.raises(selection.SelectionError, match="no parent path"):
        selection.scope_predicate("b", uuid4(), tables, options)
    entries["b"] = TableEntry("b", Scope.TENANT_CHILD, Policy.EXPORT, (ParentHop("a_id", "b"),))
    with pytest.raises(selection.SelectionError, match="too deep"):
        selection.scope_predicate("b", uuid4(), tables, options)


def test_identity_via_clause(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = MetaData()
    tables = {
        "people": Table("people", meta, Column("id", Uuid(), primary_key=True)),
        "members": Table(
            "members",
            meta,
            Column("id", Uuid(), primary_key=True),
            Column("organization_id", Uuid()),
            Column("person_id", Uuid()),
        ),
    }
    _patch_entries(
        monkeypatch,
        {
            "people": TableEntry(
                "people", Scope.IDENTITY, Policy.EXPORT, via=MembershipVia("members", "person_id")
            ),
            "members": TableEntry("members", Scope.IDENTITY, Policy.EXPORT),
        },
    )
    sql = str(selection.scope_predicate("people", uuid4(), tables, ExportOptions()))
    assert "IN (SELECT members.person_id" in sql and "members.organization_id" in sql


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"date_from": datetime(2026, 1, 1, tzinfo=UTC)}, ">="),
        ({"date_to": datetime(2026, 1, 1, tzinfo=UTC)}, "<="),
    ],
)
def test_one_sided_date_ranges(kwargs: dict[str, Any], expected: str) -> None:
    from app.db.base import Base

    sql = str(
        selection.scope_predicate(
            "audit_logs", uuid4(), Base.metadata.tables, ExportOptions(**kwargs)
        )
    )
    assert expected in sql and ("<=" in sql) is (expected == "<=")


def test_date_scope_off_means_no_filter() -> None:
    from app.db.base import Base

    options = ExportOptions(
        date_from=datetime(2026, 1, 1, tzinfo=UTC), date_scopes=frozenset({"chat"})
    )
    sql = str(selection.scope_predicate("audit_logs", uuid4(), Base.metadata.tables, options))
    assert "created_at" not in sql


async def test_every_exported_table_selects_on_sqlite(db_session: AsyncSession) -> None:
    from sqlalchemy import select

    from app.db.base import Base
    from app.domains.portability.registry import exported_tables

    tables = Base.metadata.tables
    options = ExportOptions(date_from=datetime(2020, 1, 1, tzinfo=UTC))
    org = uuid4()
    for name in exported_tables():
        predicate = selection.scope_predicate(name, org, tables, options)
        await db_session.execute(
            select(tables[name].c[next(iter(tables[name].c.keys()))]).where(predicate)
        )
    assert export_order(tables)[0]


async def test_composite_keyset_pagination(db_session: AsyncSession) -> None:
    meta = MetaData()
    table = Table(
        "pairs",
        meta,
        Column("a", Integer, primary_key=True),
        Column("b", Integer, primary_key=True),
        Column("v", String(5)),
    )
    connection = await db_session.connection()
    await connection.run_sync(meta.create_all)
    await db_session.execute(
        insert(table), [{"a": a, "b": b, "v": f"{a}{b}"} for a in range(3) for b in range(3)]
    )
    batches = [
        batch
        async for batch in selection.iter_batches(
            db_session, table, ("v",), table.c.a >= 0, batch_size=4
        )
    ]
    assert [len(b) for b in batches] == [4, 4, 1]
    flat = [row["v"] for batch in batches for row in batch]
    assert flat == [f"{a}{b}" for a in range(3) for b in range(3)]
    # an exact multiple ends with one empty read, never a duplicate
    exact = [
        batch
        async for batch in selection.iter_batches(
            db_session, table, ("v",), table.c.a >= 1, batch_size=3
        )
    ]
    assert [len(b) for b in exact] == [3, 3]


# ----------------------------------------------------------------------------- bridge


async def test_bridge_iterate_and_close_variants() -> None:
    loop = asyncio.get_running_loop()
    bridge = LoopBridge(loop)
    closed: list[bool] = []

    async def gen() -> AsyncIterator[int]:
        try:
            yield 1
            yield 2
        finally:
            closed.append(True)

    class Plain:
        """An async iterator without ``aclose``."""

        def __init__(self) -> None:
            self.left = [7]

        def __aiter__(self) -> Plain:
            return self

        async def __anext__(self) -> int:
            if not self.left:
                raise StopAsyncIteration
            return self.left.pop()

    def work() -> tuple[list[int], list[int], list[int]]:
        full = list(bridge.iterate(gen()))
        partial = []
        for item in bridge.iterate(gen()):
            partial.append(item)
            break
        return full, partial, list(bridge.iterate(Plain()))

    assert await asyncio.to_thread(work) == ([1, 2], [1], [7])
    assert closed == [True, True]
    assert await asyncio.to_thread(bridge.run, asyncio.sleep(0, "x")) == "x"


# --------------------------------------------------------------------------- progress


async def test_tracker_counts_flushes_and_cancels() -> None:
    sink = MemorySink()
    tracker = ProgressTracker(sink, flush_every=2)
    await tracker.stage("objects", note="x")
    await tracker.batch(rows=2, nbytes=10, objects=1)  # pending 1: only the cancel check
    assert len(sink.published) == 1
    await tracker.batch(rows=1)  # pending 2: flush
    assert len(sink.published) == 2
    state = sink.published[-1][1]
    assert (state["rows"], state["bytes"], state["objects"], state["note"]) == (3, 10, 1, "x")
    stopper = ProgressTracker(MemorySink(cancel_after=0), flush_every=5)
    with pytest.raises(ExportCancelled):
        await stopper.batch(rows=1)
    flusher = ProgressTracker(MemorySink(cancel_after=0), flush_every=1)
    with pytest.raises(ExportCancelled):
        await flusher.flush()
    assert Progress().as_json()["rows"] == 0


def test_findings_enforce() -> None:
    findings = Findings()
    findings.note("fine")
    findings.enforce(True)
    findings.problem("bad")
    findings.enforce(False)
    with pytest.raises(StrictExportError):
        findings.enforce(True)
    assert findings.warnings == ["fine", "bad"]


# ------------------------------------------------------------------------- passphrase


def test_passphrase_envelope() -> None:
    envelope = seal_passphrase("a long enough phrase", now=1000.0)
    assert "a long enough phrase" not in envelope
    assert open_passphrase(envelope, now=1100.0) == "a long enough phrase"
    with pytest.raises(PassphraseEnvelopeError):
        open_passphrase(envelope, now=1000.0 + 7200)
    assert open_passphrase(envelope, ttl_seconds=10_000, now=1000.0 + 7200)
    for bad in ("", "garbage", envelope[:-4] + "AAAA"):
        with pytest.raises(PassphraseEnvelopeError):
            open_passphrase(bad)
    from app.shared.crypto.credential_cipher import CredentialCipher

    wrong_shape = CredentialCipher().encrypt('{"x": 1}').ciphertext
    with pytest.raises(PassphraseEnvelopeError):
        open_passphrase(wrong_shape)


# -------------------------------------------------------------------------------- graph


def test_graph_driver_follows_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients import neo4j_client
    from app.core.config import settings

    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert graph_driver() is None
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(neo4j_client, "get_driver", lambda: "driver")
    assert graph_driver() == "driver"


def test_graph_value_conversions() -> None:
    class Spatial:
        def __str__(self) -> str:
            return "POINT(1 2)"

    value = graph_value({"a": [1, (2, None)], "b": True, "c": 1.5, "d": "s", "e": Spatial()})
    assert value == {"a": [1, [2, None]], "b": True, "c": 1.5, "d": "s", "e": "POINT(1 2)"}


# ------------------------------------------------------------------------------ vectors


async def test_resolve_source_prefers_the_org_index_then_platform_then_legacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import settings
    from app.domains.vector_index.services import generation_service, org_index_service

    def target(generation: int) -> Any:
        return generation_service.GenerationTarget(
            collection_name=f"c{generation}",
            embedding_model="m",
            vector_size=8,
            generation=generation,
        )

    state: dict[str, Any] = {"org": SimpleNamespace(active=target(3)), "platform": None}

    async def org_state(_org: UUID) -> Any:
        return state["org"]

    async def snapshot_() -> Any:
        return SimpleNamespace(active=state["platform"])

    monkeypatch.setattr(org_index_service, "org_state", org_state)
    monkeypatch.setattr(generation_service.registry, "snapshot", snapshot_)
    org = uuid4()
    assert (await vectors.resolve_source(org)).label == "org-gen3"
    state["org"] = SimpleNamespace(active=None)
    state["platform"] = target(2)
    assert (await vectors.resolve_source(org)).label == "platform-gen2"
    state["org"], state["platform"] = None, None
    source = await vectors.resolve_source(org)
    assert source.label == "legacy" and source.target.vector_size == settings.qdrant_vector_size
    info = vectors.embedding_info(source)
    assert info.vector_size == source.target.vector_size and info.distance


# ------------------------------------------------------------------------------ snapshot


class _Dialect:
    name = "postgresql"


class _FakePgSession:
    def __init__(self) -> None:
        self.info: dict[str, Any] = {}
        self.calls: list[Any] = []

    def get_bind(self) -> Any:
        return SimpleNamespace(dialect=_Dialect())

    async def connection(self, execution_options: Any = None) -> None:
        self.calls.append(("connection", execution_options))

    async def execute(self, statement: Any) -> None:
        self.calls.append(("execute", str(statement)))

    async def rollback(self) -> None:
        self.calls.append(("rollback", None))

    async def close(self) -> None:
        self.calls.append(("close", None))


async def test_postgres_snapshot_is_repeatable_read_read_only() -> None:
    fake = _FakePgSession()
    org = uuid4()
    async with snapshot.open_snapshot(org, session_factory=lambda: fake) as snap:  # type: ignore[arg-type,return-value]
        assert snap.source == "custom" and snap.snapshot_at.tzinfo is not None
    assert fake.info["organization_id"] == org
    assert fake.calls[0] == (
        "connection",
        {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True},
    )
    assert [c[0] for c in fake.calls] == ["connection", "execute", "rollback", "close"]


@pytest.mark.parametrize(("target", "has_engine", "source"), [
    ("replica", True, "replica"),
    ("replica", False, "primary"),
    ("primary", True, "primary"),
])  # fmt: skip
async def test_snapshot_routes_to_the_replica_only_when_it_exists(
    monkeypatch: pytest.MonkeyPatch, target: str, has_engine: bool, source: str
) -> None:
    from app.db import replica
    from app.db import session as db_module

    async def decision() -> Any:
        return SimpleNamespace(target=target)

    monkeypatch.setattr(replica, "choose_reporting_target", decision)
    monkeypatch.setattr(db_module, "get_reporting_engine", lambda: object() if has_engine else None)
    factory, label = await snapshot._choose_factory()
    assert label == source
    assert factory is (
        db_module.ReportingSessionLocal if source == "replica" else db_module.SessionLocal
    )


async def test_snapshot_default_factory_comes_from_the_router(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePgSession()

    async def choose() -> Any:
        return (lambda: fake), "primary"

    monkeypatch.setattr(snapshot, "_choose_factory", choose)
    async with snapshot.open_snapshot(uuid4()) as snap:
        assert snap.source == "primary"


# ------------------------------------------------------------------------------- misc


def test_failure_messages_are_fixed_and_safe() -> None:
    assert ej._failure(ExportCancelled())[1] == ej.MESSAGE_CANCELLED
    assert ej._failure(StrictExportError("x"))[1] == ej.MESSAGE_STRICT
    assert ej._failure(ArchiveError("secret path"))[1] == ej.MESSAGE_ARCHIVE
    assert ej._failure(ej.ArchiveUploadError("k"))[1] == ej.MESSAGE_UPLOAD
    assert ej._failure(ValueError("secret"))[1] == ej.MESSAGE_FAILED


def test_changes_after_handles_aware_values() -> None:
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    assert changes._after(moment + timedelta(seconds=1), moment)
    assert not changes._after(moment, moment)
    assert changes._after(datetime(2026, 1, 2), moment)  # naive means UTC


def test_instance_and_head_labels() -> None:
    from app.domains.portability.services.export.runner import alembic_head, instance_id

    assert instance_id().startswith("instance-") and instance_id() == instance_id()
    assert alembic_head()


def test_archive_encoding_accepts_every_kind_the_plan_produces() -> None:
    from app.domains.portability.archive import dumps_row

    row = {
        "d": Decimal("1.50"),
        "t": time(1, 2),
        "date": date(2026, 1, 1),
        "when": datetime(2026, 1, 1, tzinfo=UTC),
        "u": uuid4(),
        "b": b"\x00",
    }
    assert io.BytesIO(dumps_row(row)).read().endswith(b"\n")
