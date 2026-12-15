"""Import apply: identity mapping, resume, cancel, rollback, isolation (R17-07, R17-08)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.core.config import settings
from app.domains.portability.services.apply.options import ApplyOptions, MemberMapping
from tests.portability_apply_scenario import Scenario, T, build, imported, source_users
from tests.portability_apply_support import put
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import World

pytest_plugins = ["tests.portability_apply_scenario"]


async def _emails(sc: Scenario) -> dict[UUID, str]:
    return {r["id"]: r["email"] for r in await source_users(sc)}


async def test_dropped_member_rows_go_to_the_named_owner(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    emails = await _emails(sc)
    options = ApplyOptions(
        audience="operator",
        mapping=MemberMapping(
            members={emails[world.user_shared].upper(): None},
            reassign_to=emails[world.user_a],
        ).normalized(),
    )
    sc = await build(db_session, world, target, extras=False, options=options)
    await sc.apply()
    org = await imported(sc)
    assert [r["id"] for r in await sc.rows("users", organization_id=org)] == [world.user_a]
    assert await sc.count("organization_members", organization_id=org) == 1
    doc = (await sc.rows("documents", id=world.doc_a1))[0]
    assert doc["uploaded_by_user_id"] == world.user_a
    session = (await sc.rows("chat_sessions", organization_id=org))[0]
    assert session["user_id"] == world.user_a
    members = (await sc.job()).progress_json["result"]["members"]
    assert members["dropped"] == 1
    assert {m["status"] for m in members["members"]} == {"created", "dropped"}


async def test_member_can_be_remapped_to_an_existing_address(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    emails = await _emails(sc)
    existing = uuid4()
    options = ApplyOptions(
        audience="operator",
        mapping=MemberMapping(members={emails[world.user_a]: "Renamed@Example.com"}).normalized(),
    )

    async def prep(s: Scenario) -> None:
        await put(s.target, "users", id=existing, email="renamed@example.com",
                  external_auth_id="ext-r")  # fmt: skip
        await s.target.commit()

    sc = await build(db_session, world, target, extras=False, options=options, prepare_target=prep)
    await sc.apply()
    org = await imported(sc)
    assert await sc.count("organization_members", organization_id=org, user_id=existing) == 1
    assert await sc.count("users", email="renamed@example.com") == 1


async def test_invalid_reassign_target_fails_before_anything_is_created(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    emails = await _emails(sc)
    options = ApplyOptions(
        audience="operator",
        mapping=MemberMapping(
            members={emails[world.user_a]: None}, reassign_to="nobody@example.com"
        ).normalized(),
    )
    sc = await build(db_session, world, target, extras=False, options=options)
    assert await sc.apply() == "failed"
    job = await sc.job()
    assert "not a member" in job.error_message and job.target_organization_id is None
    assert await sc.count("organizations", id=ia.organization_id_for(sc.job_id)) == 0


async def test_remap_mode_rewrites_keys_and_json_references(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    from uuid import uuid5

    sc = await build(db_session, world, target, extras=False)

    async def prep(s: Scenario) -> None:
        victim = uuid4()
        await put(s.target, "organizations", id=victim, name="V", slug="victim")
        await put(s.target, "documents", id=world.doc_a1, organization_id=victim,
                  uploaded_by_user_id=uuid4(), filename="v.pdf", file_type="pdf",
                  storage_bucket="b", storage_object_key="k", status="indexed")  # fmt: skip
        await s.target.commit()

    sc = await build(db_session, world, target, prepare_target=prep)
    await sc.apply()
    org = await imported(sc)
    plan = (await sc.job()).plan_json["plan"]
    assert plan["id_mode"] == "remap" and plan["id_collisions"]["documents"] == 1
    new_doc = uuid5(org, str(world.doc_a1))
    docs = {r["id"] for r in await sc.rows("documents", organization_id=org)}
    assert new_doc in docs and world.doc_a1 not in docs
    chunk = (await sc.rows("document_chunks", organization_id=org))[0]
    assert chunk["document_id"] in docs
    new_chunks = {uuid5(org, str(c)) for c in world.chunk_ids_a}
    assert {r["id"] for r in await sc.rows("document_chunks", organization_id=org)} == new_chunks
    second = next(r for r in await sc.rows("document_chunks") if r["parent_chunk_id"])
    assert second["parent_chunk_id"] in new_chunks
    duplicate = (await sc.rows("documents", id=uuid5(org, str(world.doc_a2))))[0]
    assert duplicate["duplicate_of_document_id"] == new_doc
    citation = (await sc.rows("citations"))[0]
    assert citation["chunk_id"] in new_chunks and citation["document_id"] in docs
    share = (await sc.rows("answer_shares", organization_id=org))[0]
    assert share["allowed_user_ids"] == [str(world.user_a)]  # users keep their archived id
    key = (await sc.rows("documents", id=new_doc))[0]["storage_object_key"]
    assert key in sc.store.objects


class Crash(BaseException):
    """A hard stop (the worker died): not an ``Exception``, so nothing handles it."""


def _fail_on_call(monkeypatch: pytest.MonkeyPatch, call: int, error: BaseException) -> None:
    from app.domains.portability.services.apply.progress import Control

    original = Control.batch_done
    seen = {"n": 0}

    async def wrapped(self: Control, state: Any, *, rows: int = 0) -> None:
        seen["n"] += 1
        if seen["n"] == call:
            raise error
        await original(self, state, rows=rows)

    monkeypatch.setattr(Control, "batch_done", wrapped)


@pytest.mark.parametrize("call", [3, 40, 80])
async def test_resume_after_a_crash_does_not_duplicate_rows(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    call: int,
) -> None:
    sc = await build(db_session, world, target, vectors=True, graph=True)
    monkeypatch.setattr(settings, "portability_job_stale_seconds", 0)  # the crashed run is stale
    with monkeypatch.context() as m:
        _fail_on_call(m, call, Crash())
        with pytest.raises(Crash):
            await sc.apply()
    job = await sc.job()
    assert job.status == "running" and job.checkpoint_json["phase"] == "apply"
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert await sc.count("documents", organization_id=org) == 3
    assert await sc.count("document_chunks", organization_id=org) == 2
    assert await sc.count("organization_members", organization_id=org) == 2
    assert await sc.count("users", organization_id=org) == 2
    chunk = next(r for r in await sc.rows("document_chunks") if r["parent_chunk_id"])
    assert chunk["parent_chunk_id"] == world.chunk_ids_a[0]
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "active"


async def test_failed_import_resumes_into_the_same_organization(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sc = await build(db_session, world, target)
    with monkeypatch.context() as m:
        _fail_on_call(m, 30, RuntimeError("boom"))
        assert await sc.apply() == "failed"
    job = await sc.job()
    assert job.status == "failed" and job.error_message == ia.MESSAGE_FAILED
    org = await sc.org()
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "import_failed"
    assert await sc.apply() == "completed"
    assert await sc.org() == org
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "active"
    assert await sc.count("documents", organization_id=org) == 3


async def test_cancel_stops_between_batches(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.apply.progress import Control

    sc = await build(db_session, world, target)
    original = Control.cancel_requested
    calls = {"n": 0}

    async def cancel(self: Control) -> bool:
        calls["n"] += 1
        return calls["n"] > 5 or await original(self)

    monkeypatch.setattr(Control, "cancel_requested", cancel)
    assert await sc.apply() == "failed"
    job = await sc.job()
    assert job.stage == "cancelled" and job.error_message == ia.MESSAGE_CANCELLED
    org = await sc.org()
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "import_failed"
    assert await sc.count("documents", organization_id=org) < 3


async def test_verification_failure_leaves_import_failed_and_rollback_removes_everything(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.apply import tables as tables_mod

    sc = await build(db_session, world, target, vectors=True, graph=True)
    real = tables_mod.insert_rows

    async def lossy(session: AsyncSession, table: Any, rows: list[dict[str, Any]]) -> None:
        await real(session, table, [] if table.name == "citations" else rows)

    monkeypatch.setattr(tables_mod, "insert_rows", lossy)
    assert await sc.apply() == "failed"
    job = await sc.job()
    assert job.error_message == ia.MESSAGE_VERIFY
    assert job.validation_errors_json == [{"code": "rows:citations"}]
    org = await sc.org()
    assert (await sc.rows("organizations", id=org))[0]["lifecycle_state"] == "import_failed"
    assert await sc.count("documents", organization_id=org) == 3
    assert any(k.startswith(f"uploads/{org}/") for k in sc.store.objects)

    removed = await ia.rollback_import(await sc.job(), env=sc.env())
    assert removed["objects"] >= 3 and removed["collections"] == 1
    assert removed["graph_nodes"] == 3
    assert await sc.count("organizations", id=org) == 0
    for name in ("documents", "document_chunks", "chat_sessions", "organization_members"):
        assert await sc.count(name) == 0, name
    assert await sc.count("users") == 0
    assert not any(k.startswith(("uploads/", "avatars/")) for k in sc.store.objects)
    assert sc.recorder.deleted_points == [("col-a", org)]
    job = await sc.job()
    assert job.stage == "rolled_back" and job.target_organization_id is None


async def test_rollback_refuses_an_active_organization(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    from app.domains.portability.services.org_lifecycle import OrganizationLifecycleError

    sc = await build(db_session, world, target)
    await sc.apply()
    await imported(sc)
    with pytest.raises(OrganizationLifecycleError):
        await ia.rollback_import(await sc.job(), env=sc.env())
    job = await sc.job()
    job.target_organization_id = None
    with pytest.raises(OrganizationLifecycleError):
        await ia.rollback_import(job, env=sc.env())


async def test_forged_organization_ids_land_only_in_the_target_organization(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    victim = uuid4()

    def forge(tables: dict[str, list[dict[str, Any]]]) -> None:
        for name, rows in tables.items():
            for row in rows:
                if "organization_id" in row and name != "organizations":
                    row["organization_id"] = str(victim)

    async def prep(s: Scenario) -> None:
        await put(s.target, "organizations", id=victim, name="Victim", slug="victim")
        await s.target.commit()

    sc = await build(db_session, world, target, edit=forge, prepare_target=prep)
    await sc.apply()
    org = await imported(sc)
    for name, table in T.items():
        if "organization_id" in table.columns:
            assert await sc.count(name, organization_id=victim) == 0, name
    assert await sc.count("documents", organization_id=org) == 3
    assert await sc.count("api_keys", organization_id=org) == 1


async def test_set_password_emails_are_sent_only_when_asked(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sent: list[dict[str, Any]] = []

    class Mailer:
        async def send_email(self, session: Any, **kwargs: Any) -> bool:
            sent.append(kwargs)
            return len(sent) < 2

    sc = await build(
        db_session,
        world,
        target,
        extras=False,
        options=ApplyOptions(audience="operator", send_set_password_emails=True),
    )
    await sc.apply(email_service=Mailer())
    org = await imported(sc)
    assert len(sent) == 2 and {s["organization_id"] for s in sent} == {org}
    assert all("reset-password#token=" in s["template_context"]["action_url"] for s in sent)
    assert await sc.count("auth_one_time_tokens") == 2
    assert (await sc.job()).progress_json["result"]["set_password_emails_sent"] == 1


async def test_claim_outcomes_and_failures(
    db_session: AsyncSession, world: World, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.portability.services.import_ import upload

    sc = await build(db_session, world, target, extras=False)
    assert (
        await ia.run_apply_job(
            organization_id=sc.operator, job_id=uuid4(), passphrase=PASSPHRASE, env=sc.env()
        )
        == "skipped"
    )
    assert await sc.apply(bypass_check=lambda: False) == "failed"
    assert (await sc.job()).error_message == ia.MESSAGE_NO_BYPASS
    job = await sc.job()
    assert job.status == "failed" and (await sc.apply()) == "skipped"  # no checkpoint to resume
    job.status = "validated"
    await sc.target.commit()
    sc.outcome = await ia.run_apply_job(
        organization_id=sc.operator, job_id=sc.job_id, passphrase="wrong passphrase!!", env=sc.env()
    )
    assert sc.outcome == "failed" and (await sc.job()).error_message == ia.MESSAGE_ARCHIVE
    job = await sc.job()
    job.status = "validated"
    await sc.target.commit()

    async def bad_sha(*_: Any, **__: Any) -> str:
        return "0" * 64

    monkeypatch.setattr(upload, "spool_upload", bad_sha)
    assert await sc.apply() == "failed" and (await sc.job()).error_message == ia.MESSAGE_UPLOAD
    job = await sc.job()
    job.status = "validated"
    await sc.target.commit()
    monkeypatch.setattr(ia, "_may_start", lambda env: _false())
    assert await sc.apply() == "busy"


async def _false() -> bool:
    return False
