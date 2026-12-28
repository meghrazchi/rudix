"""Import apply: round trip with the real exporter into a second database (R17-07, R17-08)."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from tests.portability_apply_scenario import Scenario, T, build, imported, source_users
from tests.portability_apply_support import put
from tests.portability_export_support import World

pytest_plugins = ["tests.portability_apply_scenario"]


async def test_round_trip_rows_and_ids(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert org != world.org_a
    row = (await sc.rows("organizations", id=org))[0]
    assert row["lifecycle_state"] == "active" and row["name"] == "A"
    assert row["slug"].startswith("A-")
    # every tenant table: rows belong to the new organization only
    for name, table in T.items():
        if "organization_id" in table.columns and name not in {"users"}:
            others = await sc.count(name)
            mine = await sc.count(name, organization_id=org)
            assert mine == others - await _foreign(sc, name, org), name
    assert await sc.count("documents", organization_id=org) == 3
    assert {r["id"] for r in await sc.rows("documents", organization_id=org)} >= {world.doc_a1}
    chunks = {r["id"]: r for r in await sc.rows("document_chunks", organization_id=org)}
    assert set(chunks) == set(world.chunk_ids_a)
    assert chunks[world.chunk_ids_a[1]]["parent_chunk_id"] == world.chunk_ids_a[0]
    assert chunks[world.chunk_ids_a[0]]["qdrant_point_id"] is None
    dup = (await sc.rows("documents", id=world.doc_a2))[0]
    assert dup["duplicate_of_document_id"] == world.doc_a1
    assert await sc.count("organization_members", organization_id=org) == 2
    result = (await sc.job()).progress_json["result"]
    assert result["organization_id"] == str(org) and result["rows"]["documents"] == 3
    assert {m["status"] for m in result["members"]["members"]} == {"created"}


async def _foreign(sc: Scenario, name: str, org: UUID) -> int:
    """Rows of the table that belong to the operator organization (not imported)."""
    return await sc.count(name, organization_id=sc.operator)


async def test_users_created_without_password_and_org_bound(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    await sc.apply()
    org = await imported(sc)
    users = await sc.rows("users", organization_id=org)
    assert len(users) == 2
    source_ext = {r["external_auth_id"] for r in await source_users(sc)}
    for user in users:
        assert user["hashed_password"] is None and user["password_state"] == "unset"
        assert user["provisioned_by"] == "manual" and user["email_verified_at"] is None
        assert user["external_auth_id"] not in source_ext
        assert user["failed_login_attempts"] == 0
    assert await sc.count("user_mfa_factors") == 0
    assert await sc.count("auth_refresh_sessions") == 0


async def test_matched_user_keeps_profile_and_only_gains_membership(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    email = next(r["email"] for r in await source_users(sc) if r["id"] == world.user_a)
    existing = uuid4()
    other_org = uuid4()

    async def prep(s: Scenario) -> None:
        await put(s.target, "organizations", id=other_org, name="Other", slug="other-x")
        await put(s.target, "users", id=existing, email=email.upper(), display_name="Mine",
                  external_auth_id="ext-mine", organization_id=other_org,
                  hashed_password="KEEP-HASH", password_state="active")  # fmt: skip
        await s.target.commit()

    sc = await build(db_session, world, target, extras=False, prepare_target=prep)
    await sc.apply()
    org = await imported(sc)
    mine = await sc.rows("users", id=existing)
    assert len(mine) == 1 and mine[0]["display_name"] == "Mine"
    assert mine[0]["hashed_password"] == "KEEP-HASH" and mine[0]["organization_id"] == other_org
    assert await sc.count("organization_members", user_id=existing) == 1
    assert await sc.count("organization_members", organization_id=org, user_id=existing) == 1
    assert await sc.count("users", organization_id=org) == 1  # only the shared user was created
    result = (await sc.job()).progress_json["result"]["members"]
    assert result["matched"] == 1 and result["created"] == 1
    assert {m["status"] for m in result["members"]} == {"matched", "created"}


async def test_secrets_reissued_and_overrides_forced(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    from tests.portability_export_support import SECRET_HASH, SECRET_KEY_HASH

    sc = await build(db_session, world, target)
    await sc.apply()
    org = await imported(sc)
    key = (await sc.rows("api_keys", organization_id=org))[0]
    assert key["status"] == "revoked" and key["key_hash"] != SECRET_KEY_HASH
    assert len(key["key_hash"]) == 64
    hook = (await sc.rows("webhooks", organization_id=org))[0]
    assert hook["status"] == "disabled" and hook["secret_hash"] != "WEBHOOK-SECRET-HASH"
    sso = (await sc.rows("org_sso_configs", organization_id=org))[0]
    scim = (await sc.rows("org_scim_configs", organization_id=org))[0]
    assert sso["enabled"] is False and scim["enabled"] is False
    assert scim["token_hash"] not in {"SCIM-SECRET-HASH", ""}
    domain = (await sc.rows("org_domain_verifications", organization_id=org))[0]
    assert domain["status"] == "pending" and domain["verified_at"] is None
    assert domain["verification_token"] != "DNS-TOKEN-A"
    share = (await sc.rows("answer_shares", organization_id=org))[0]
    assert share["token"] != "SHARE-TOKEN-A" and share["id"] == sc.extras["share"]
    dump = json.dumps([dict(r) for r in await sc.rows("users")], default=str)
    assert SECRET_HASH not in dump


async def test_unknown_permissions_and_flags_are_skipped(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    await sc.apply()
    org = await imported(sc)
    perms = await sc.rows("custom_role_permissions", custom_role_id=sc.extras["role"])
    assert len(perms) == 1 and perms[0]["permission"] != "bogus.permission"
    flags = await sc.rows("org_feature_flag_overrides", organization_id=org)
    assert [f["flag_name"] for f in flags] != ["bogus_flag"] and len(flags) == 1


async def test_history_keeps_timestamps_and_is_marked_imported(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    source_audit = (await sc.source.execute(select(T["audit_logs"]))).mappings().all()
    await sc.apply()
    org = await imported(sc)
    audit = (await sc.rows("audit_logs", organization_id=org))[0]
    usage = (await sc.rows("usage_events", organization_id=org))[0]
    assert audit["metadata"] == {"imported": True} and usage["metadata"] == {"imported": True}
    assert str(audit["created_at"])[:19] == str(source_audit[0]["created_at"])[:19]


async def test_files_are_rewritten_under_the_new_organization(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    await sc.apply()
    org = await imported(sc)
    docs = {r["filename"]: r for r in await sc.rows("documents", organization_id=org)}
    for name in ("one.pdf", "two.pdf", "gone.pdf"):
        assert docs[name]["storage_object_key"].startswith(f"uploads/{org}/")
        assert docs[name]["storage_bucket"] == settings.object_storage_bucket
    assert (
        sc.store.objects[docs["one.pdf"]["storage_object_key"]]
        == world.storage[world.key_a("one.pdf")]
    )
    assert docs["two.pdf"]["storage_object_key"] in sc.store.objects
    assert docs["gone.pdf"]["storage_object_key"] not in sc.store.objects
    assert not any(str(world.org_a) in key for key in sc.store.objects if "portability" not in key)
    avatars = [k for k in sc.store.objects if k.startswith("avatars/")]
    user = (await sc.rows("users", id=world.user_shared))[0]
    assert avatars == [f"avatars/{user['id']}/face.png"]
    assert user["avatar_url"] == avatars[0]


async def test_vectors_reused_with_rewritten_payload(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, vectors=True)
    await sc.apply()
    org = await imported(sc)
    plan = (await sc.job()).plan_json["plan"]["embedding"]
    assert plan["decision"] == "reuse"
    collection, points = sc.recorder.upserts[0]
    assert collection == "col-a" and len(points) == 2  # the alien point has no imported chunk
    for point in points:
        assert point.payload["organization_id"] == str(org)
        assert point.payload["chunk_id"] in {str(c) for c in world.chunk_ids_a}
    chunks = {str(r["id"]): r for r in await sc.rows("document_chunks", organization_id=org)}
    for point in points:
        assert chunks[point.payload["chunk_id"]]["qdrant_point_id"] == str(point.id)
    assert not sc.recorder.enqueued
    result = (await sc.job()).progress_json["result"]
    assert result["vectors"] == 2 and result["reembed_queued"] == 0


async def test_re_embed_path_queues_documents(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    await sc.apply()
    org = await imported(sc)
    assert [c[0].name for c in sc.recorder.enqueued] == ["documents.reindex"] * 3
    assert {c[1][0] for c in sc.recorder.enqueued} == {
        str(world.doc_a1),
        str(world.doc_a2),
        str(world.doc_a_missing),
    }
    for _, _, kwargs in sc.recorder.enqueued:
        assert kwargs["organization_id"] == str(org) and kwargs["user_id"]
    assert not sc.recorder.upserts
    assert (await sc.job()).progress_json["result"]["reembed_queued"] == 3


async def test_graph_is_merged_under_the_new_organization(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, graph=True)
    await sc.apply()
    org = await imported(sc)
    assert sc.graph is not None
    queries = [(q, p) for q, p in sc.graph.queries if q.startswith("UNWIND")]
    assert len(queries) == 4
    nodes = [p for q, p in queries if "MERGE (n:" in q]
    assert {p["org"] for _, p in queries} == {str(org)}
    props = [r["props"] for p in nodes for r in p["rows"]]
    assert all(p["organization_id"] == str(org) for p in props)
    edges = [(q, p) for q, p in queries if "MERGE (a)" in q]
    assert any("{relation_id: row.rid}" in q for q, _ in edges)
    graph = (await sc.job()).progress_json["result"]["graph"]
    assert graph == {"nodes": 2, "relationships": 2, "skipped": False}
    # the unkeyed node and the unsafe relationship type were skipped, not sent
    assert not any("BAD TYPE" in q or "Mystery" in q for q, _ in queries)


async def test_graph_skipped_without_a_driver(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, graph=True)
    sc.graph = None
    await sc.apply()
    await imported(sc)
    assert (await sc.job()).progress_json["result"]["graph"]["skipped"] is True


async def test_no_side_effects_for_imported_rows(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target)
    await sc.apply()
    await imported(sc)
    for table in ("outbox_messages", "webhook_deliveries", "email_delivery_logs", "failed_jobs"):
        assert await sc.count(table) == 0, table
    assert await sc.count("notifications") == 1  # the imported row itself, data not an event
    # only the explicit re-embed tasks were queued; no email, webhook or usage task
    assert {c[0].name for c in sc.recorder.enqueued} == {"documents.reindex"}
    assert await sc.count("usage_events") == 1
