"""Units of the apply step: ids, paths, keys, options, identity, writer, verification."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import Column, MetaData, String, Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.domains.portability.services.apply import fulltext, keys, reissue, verify, writer
from app.domains.portability.services.apply.identity import IdentityError, plan_identity
from app.domains.portability.services.apply.ids import IdMapper, parse_uuid
from app.domains.portability.services.apply.jsonpaths import map_path, segments
from app.domains.portability.services.apply.options import (
    ApplyOptions,
    MappingError,
    MemberMapping,
    attach_options,
    options_from_parameters,
    parse_mapping,
)
from app.domains.portability.services.apply.scope import scope_clause

T = Base.metadata.tables
ORG = uuid4()


def test_parse_uuid() -> None:
    value = uuid4()
    assert parse_uuid(value) == value and parse_uuid(str(value)) == value
    assert parse_uuid("nope") is None and parse_uuid(3) is None


def test_id_mapper_modes_and_free_form_ids() -> None:
    old_user, new_user, doc = uuid4(), uuid4(), uuid4()
    preserve = IdMapper("preserve", ORG, {old_user: new_user})
    remap = IdMapper("remap", ORG, {old_user: new_user})
    assert preserve.row_id(doc) == doc and preserve.row_id("x") == "x"
    assert remap.row_id(doc) == uuid5(ORG, str(doc)) and remap.row_id("x") == "x"
    assert preserve.user_id(old_user) == new_user and preserve.user_id("zzz") is None
    assert preserve.user_id(uuid4()) is None
    assert remap.any_id("plain") == "plain" and remap.any_id(str(ORG)) == str(ORG)
    assert remap.any_id(str(old_user)) == str(new_user)
    assert remap.any_id(str(doc)) == str(uuid5(ORG, str(doc)))
    assert preserve.any_id(str(doc)) == str(doc)


def test_id_mapper_json_paths() -> None:
    old, new, doc = uuid4(), uuid4(), uuid4()
    preserve = IdMapper("preserve", ORG, {old: new})
    remap = IdMapper("remap", ORG, {old: new})
    assert preserve.json_value([str(doc)], "$[*]", "collections") == [str(doc)]
    assert preserve.json_value(f'["{old}", "{uuid4()}", 5]', "$[*]", "users") == [str(new)]
    assert remap.json_value([str(doc), 7], "$[*]", "collections") == [str(uuid5(ORG, str(doc))), 7]


def test_json_paths() -> None:
    assert segments("$") == [] and segments("$.a[*].b") == [".a", "[*]", ".b"]
    for bad in ("a", "$.1x", "$[0]"):
        with pytest.raises(ValueError):
            segments(bad)
    upper = str.upper
    assert map_path({"a": ["x", "y"]}, "$.a[*]", upper) == {"a": ["X", "Y"]}
    assert map_path({"a": 1}, "$.a[*]", upper) == {"a": 1}  # not a list: unchanged
    assert map_path({"b": 1}, "$.a", upper) == {"b": 1}  # missing key: unchanged
    assert map_path("x", "$.a", upper) == "x"
    assert map_path(["a", "b"], "$[*]", lambda v: None if v == "a" else v) == ["b"]


def test_object_keys() -> None:
    org, user = uuid4(), uuid4()
    old = f"uploads/{uuid4()}/{uuid4()}/doc.pdf"
    assert keys.document_key(old, org, "r") == f"uploads/{org}/{old.split('/', 2)[2]}"
    for external in ("https://x/y", "http://x/y", "data:text/plain;base64,AAA"):
        assert keys.document_key(external, org, "r") == f"uploads/{org}/imported-unavailable/r"
    assert keys.is_unavailable(f"uploads/{org}/imported-unavailable/r")
    assert not keys.is_unavailable(old)
    for bad in ("elsewhere/key", f"uploads/{uuid4()}/../x", f"uploads/{uuid4()}/a\\b"):
        assert keys.document_key(bad, org, "r") == f"uploads/{org}/imported-unavailable/r"
    assert keys.avatar_key(f"avatars/{uuid4()}/me.png", user) == f"avatars/{user}/me.png"
    assert keys.avatar_key(None, user) is None and keys.avatar_key("", user) is None
    assert keys.avatar_key("https://x/a.png", user) == "https://x/a.png"
    assert keys.avatar_key("other/a.png", user) is None


def test_reissue_values_fit_their_columns() -> None:
    meta = MetaData()
    table = Table(
        "t", meta, Column("token", String(10)), Column("key_hash", String(64)),
        Column("short_hash", String(16)), Column("external_auth_id", String(255)),
    )  # fmt: skip
    assert len(reissue.fresh_value("t", table.c.token)) == 10
    assert len(reissue.fresh_value("t", table.c.key_hash)) == 64
    assert len(reissue.fresh_value("t", table.c.short_hash)) == 16
    assert reissue.fresh_value("users", table.c.external_auth_id).startswith("manual:")
    assert reissue.fresh_value("t", table.c.key_hash) != reissue.fresh_value("t", table.c.key_hash)


def test_options() -> None:
    assert parse_mapping(None) == MemberMapping()
    mapping = parse_mapping(
        {"members": {" A@X.io ": "B@X.io", "c@x.io": None}, "reassign_to": "B@X.io"}
    )
    assert mapping.members == {"a@x.io": "b@x.io", "c@x.io": None}
    assert mapping.reassign_to == "b@x.io"
    for bad in ({"members": {"noat": None}}, {"extra": 1}, {"reassign_to": "x"}):
        with pytest.raises(MappingError):
            parse_mapping(bad)
    stored = attach_options(
        {"keep": 1}, ApplyOptions(mapping=mapping, send_set_password_emails=True)
    )
    assert stored["keep"] == 1
    options = options_from_parameters(stored)
    assert options.send_set_password_emails and options.mapping.reassign_to == "b@x.io"
    assert options_from_parameters(None) == ApplyOptions()
    with pytest.raises(MappingError):
        options_from_parameters({"apply": {"unknown": 1}})


async def _no_users(emails: list[str]) -> dict[str, UUID]:
    return {}


async def _no_ids(ids: list[UUID]) -> set[UUID]:
    return set()


def _user(email: str, **extra: Any) -> dict[str, Any]:
    return {"id": uuid4(), "email": email, "display_name": "N", "is_active": True, **extra}


async def test_identity_merges_members_that_map_to_the_same_address() -> None:
    a, b = _user("a@x.io"), _user("b@x.io")
    members = [{"user_id": a["id"], "role": "owner"}, {"user_id": b["id"], "role": "member"}]
    result = await plan_identity(
        [a, b], members, MemberMapping(members={"b@x.io": "a@x.io"}),
        new_org=ORG, lookup=_no_users, id_lookup=_no_ids, stored_avatars=set(),
        audience="operator",
    )  # fmt: skip
    assert result.user_map[a["id"]] == result.user_map[b["id"]]
    assert len(result.created_ids) == 1 and len(result.member_targets) == 1


async def test_identity_errors_and_default_owner() -> None:
    a = _user("a@x.io")
    with pytest.raises(IdentityError) as error:
        await plan_identity(
            [a], [], MemberMapping(members={"a@x.io": None}),
            new_org=ORG, lookup=_no_users, id_lookup=_no_ids, stored_avatars=set(),
            audience="operator",
        )  # fmt: skip
    assert error.value.code == "no_members"
    b, c = _user("b@x.io"), _user("c@x.io")
    taken = {b["id"]}

    async def ids(_: list[UUID]) -> set[UUID]:
        return taken

    result = await plan_identity(
        [a, b, c],
        [{"user_id": c["id"], "role": "owner"}, {"user_id": "junk"}],
        MemberMapping(members={"a@x.io": None}),
        new_org=ORG, lookup=_no_users, id_lookup=ids, stored_avatars=set(),
        audience="operator",
    )  # fmt: skip
    assert result.fallback_user == result.user_map[c["id"]]  # the owner is the default target
    assert result.user_map[b["id"]] == uuid5(ORG, str(b["id"]))  # id taken on the target
    assert result.user_map[a["id"]] == result.fallback_user


def test_writer_statements_and_groups() -> None:
    table = T["documents"]
    pg = writer.insert_statement("postgresql", table).compile(dialect=postgresql.dialect())
    assert "ON CONFLICT DO NOTHING" in str(pg)
    assert "ON CONFLICT" not in str(writer.insert_statement("mysql", table))
    groups = writer.group_by_keys([{"a": 1}, {"b": 2}, {"a": 3}])
    assert sorted(len(g) for g in groups) == [1, 2]


async def test_fulltext_only_on_postgres(db_session: AsyncSession) -> None:
    chunks = T["document_chunks"]
    sql = str(fulltext.fts_update_statement(chunks, [1]).compile(dialect=postgresql.dialect()))
    assert "to_tsvector" in sql and "fts_vector" in sql
    assert await fulltext.rebuild_fts(db_session, chunks, []) is False
    assert await fulltext.rebuild_fts(db_session, chunks, [uuid4()]) is False  # sqlite


def test_scope_clauses() -> None:
    assert "organization_id" in str(scope_clause(T["documents"], ORG, T))
    child = str(scope_clause(T["chat_messages"], ORG, T))
    assert "chat_session_id IN" in child
    assert scope_clause(T["billing_plans"], ORG, T) is None
    bare = Table("documents", MetaData(), Column("id", String, primary_key=True))
    assert scope_clause(T["document_pages"], ORG, {**T, "documents": bare}) is None


def _run(**parts: Any) -> Any:
    return SimpleNamespace(**parts)


async def test_verify_branches() -> None:
    out = verify.Verification()
    plan = SimpleNamespace(
        embedding=SimpleNamespace(decision="reuse", vector_points=5),
        graph=SimpleNamespace(nodes=2, relationships=1),
    )
    run = _run(state=SimpleNamespace(counters={"vectors": 2}), plan=plan,
               env=SimpleNamespace(graph_driver=object()))  # fmt: skip
    verify._vectors_and_graph(run, out)
    assert out.failures == ["vectors", "graph"] and not out.ok
    ok = verify.Verification()
    verify._vectors_and_graph(
        _run(state=SimpleNamespace(counters={"vectors": 5, "graph_nodes": 2, "graph_relationships": 1}),
             plan=plan, env=SimpleNamespace(graph_driver=object())),
        ok,
    )  # fmt: skip
    assert ok.ok
    none = verify.Verification()
    await verify._citations(_run(env=SimpleNamespace(tables={})), none)
    await verify._files(_run(env=SimpleNamespace(storage_client=None)), none)
    await verify._users(_run(identity=SimpleNamespace(created_ids=[])), none)
    assert none.ok and none.checked == {}


async def test_verify_files_and_users_failures(db_session: AsyncSession) -> None:
    ref = SimpleNamespace(table="documents", column="storage_object_key", row_id=str(uuid4()),
                          key=f"uploads/{uuid4()}/u/a.pdf", size=3)  # fmt: skip
    ids = IdMapper("preserve", ORG, {})
    identity = SimpleNamespace(user_map={}, created_ids=[uuid4()])

    class Store:
        def __init__(self, size: int | None) -> None:
            self.size = size

        def head_object(self, **_: Any) -> dict[str, Any]:
            if self.size is None:
                raise KeyError("gone")
            return {"ContentLength": self.size}

    def run(store: Store) -> Any:
        return _run(
            env=SimpleNamespace(storage_client=store, bucket="b", tables=T),
            refs_by_sha={"s": [ref]}, new_org=ORG, ids=ids, identity=identity,
            tenant_session=lambda: db_session,
        )  # fmt: skip

    for store, failures in ((Store(None), ["files"]), (Store(9), ["files"]), (Store(3), [])):
        out = verify.Verification()
        await verify._files(run(store), out)
        assert out.failures == failures
    out = verify.Verification()
    await verify._users(run(Store(3)), out)
    assert out.failures == ["users"]
    assert await verify._count(run(Store(3)), T["billing_plans"]) is None
