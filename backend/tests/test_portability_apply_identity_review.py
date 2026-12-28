"""Apply review (R17-07/08): who an import may enrol, who owns the new organization."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.services.apply.identity import (
    IdentityError,
    identity_from_json,
    identity_to_json,
    plan_identity,
)
from app.domains.portability.services.apply.options import (
    ApplyOptions,
    MappingError,
    MemberMapping,
    attach_options,
    options_from_parameters,
)
from tests.portability_apply_scenario import Scenario, build, imported, source_users
from tests.portability_apply_support import job_row, put
from tests.portability_export_support import World

pytest_plugins = ["tests.portability_apply_scenario"]
ORG = uuid4()
ACTING = uuid4()


async def _ids(_: list[UUID]) -> set[UUID]:
    return set()


def _user(email: str) -> dict[str, Any]:
    return {"id": uuid4(), "email": email, "display_name": "N", "is_active": True}


def _lookup(found: dict[str, UUID]) -> Any:
    async def lookup(emails: list[str]) -> dict[str, UUID]:
        return {e: found[e] for e in emails if e in found}

    return lookup


async def _plan(users: list[dict[str, Any]], roles: list[str], **kwargs: Any) -> Any:
    members = [{"user_id": u["id"], "role": r} for u, r in zip(users, roles, strict=True)]
    found = kwargs.pop("existing", {})
    return await plan_identity(
        users, members, kwargs.pop("mapping", MemberMapping()), new_org=ORG,
        lookup=_lookup(found), id_lookup=_ids, stored_avatars=set(), **kwargs,
    )  # fmt: skip


async def test_owner_audience_needs_an_acting_user() -> None:
    with pytest.raises(IdentityError) as error:
        await _plan([_user("a@x.io")], ["owner"])
    assert error.value.code == "no_owner"


async def test_owner_audience_skips_existing_users_that_are_not_allowed() -> None:
    a, b = _user("a@x.io"), _user("b@x.io")
    mine = uuid4()
    result = await _plan(
        [a, b], ["owner", "member"], existing={"a@x.io": mine}, audience="owner", acting_user=ACTING
    )
    assert result.skipped_existing == 1 and result.matched == 0
    assert result.user_map[a["id"]] == ACTING == result.fallback_user  # rows go to the owner
    assert a["id"] in result.dropped_users and mine not in result.member_targets
    assert result.member_targets == {result.user_map[b["id"]], ACTING}
    assert result.synthetic_members == [ACTING] and result.role_overrides[ACTING] == "owner"
    emails = {m.email for m in result.members}
    assert emails == {"b@x.io"}  # the skipped address is only counted, never listed
    assert result.summary()["skipped_existing"] == 1 and result.dropped == 0


async def test_allowed_existing_owner_is_enrolled_below_owner() -> None:
    a, b = _user("a@x.io"), _user("b@x.io")
    mine, other = uuid4(), uuid4()
    result = await _plan(
        [a, b], ["owner", "admin"], existing={"a@x.io": mine, "b@x.io": other},
        mapping=MemberMapping(allow_existing=["a@x.io"]), audience="owner", acting_user=ACTING,
    )  # fmt: skip
    assert result.matched == 1 and result.skipped_existing == 1
    assert result.user_map[a["id"]] == mine and result.role_overrides[mine] == "admin"
    assert result.role_overrides[ACTING] == "owner"


async def test_acting_user_that_is_a_matched_member_owns_without_a_second_row() -> None:
    a = _user("a@x.io")
    result = await _plan(
        [a], ["admin"], existing={"a@x.io": ACTING},
        mapping=MemberMapping(allow_existing=["a@x.io"]), audience="owner", acting_user=ACTING,
    )  # fmt: skip
    assert result.synthetic_members == [] and result.role_overrides == {ACTING: "owner"}
    assert result.member_targets == {ACTING}


async def test_owner_audience_with_nobody_left_still_gets_the_acting_owner() -> None:
    a = _user("a@x.io")
    result = await _plan(
        [a], ["owner"], mapping=MemberMapping(members={"a@x.io": None}),
        audience="owner", acting_user=ACTING,
    )  # fmt: skip
    assert result.member_targets == {ACTING} and result.created_ids == []
    with pytest.raises(IdentityError) as error:
        await _plan(
            [a], ["owner"],
            mapping=MemberMapping(members={"a@x.io": None}, reassign_to="x@x.io"),
            audience="owner", acting_user=ACTING,
        )  # fmt: skip
    assert error.value.code == "reassign_target_invalid"


async def test_operator_audience_needs_an_owner_or_names_one() -> None:
    a, b = _user("a@x.io"), _user("b@x.io")
    with pytest.raises(IdentityError) as error:
        await _plan([a, b], ["admin", "member"], audience="operator")
    assert error.value.code == "no_owner"
    # the only owner is dropped by the mapping: still ownerless
    with pytest.raises(IdentityError):
        await _plan(
            [a, b], ["owner", "member"], mapping=MemberMapping(members={"a@x.io": None}),
            audience="operator",
        )  # fmt: skip
    kept = await _plan([a, b], ["admin", "member"], audience="operator", owner_email="b@x.io")
    assert kept.role_overrides == {kept.user_map[b["id"]]: "owner"}
    assert kept.synthetic_members == []
    outside = uuid4()
    named = await _plan(
        [a, b], ["admin", "member"], audience="operator", owner_email="boss@x.io",
        existing={"boss@x.io": outside},
    )  # fmt: skip
    assert named.synthetic_members == [outside] and named.role_overrides == {outside: "owner"}
    with pytest.raises(IdentityError) as unknown:
        await _plan([a, b], ["admin", "member"], audience="operator", owner_email="who@x.io")
    assert unknown.value.code == "owner_invalid"


async def test_operator_audience_still_matches_every_existing_user() -> None:
    a = _user("a@x.io")
    mine = uuid4()
    result = await _plan([a], ["owner"], existing={"a@x.io": mine}, audience="operator")
    assert result.matched == 1 and result.skipped_existing == 0 and result.role_overrides == {}


async def test_identity_plan_survives_a_checkpoint_round_trip() -> None:
    a, b = _user("a@x.io"), _user("b@x.io")
    result = await _plan(
        [a, b], ["owner", "member"], existing={"a@x.io": uuid4()}, audience="owner",
        acting_user=ACTING,
    )  # fmt: skip
    back = identity_from_json(identity_to_json(result))
    assert back.skipped_existing == 1 and back.synthetic_members == [ACTING]
    assert back.role_overrides == result.role_overrides and back.user_map == result.user_map
    legacy = identity_to_json(result)
    for key in ("skipped_existing", "roles", "synthetic"):
        del legacy[key]  # a checkpoint written before the review still loads
    old = identity_from_json(legacy)
    assert old.skipped_existing == 0 and old.role_overrides == {} and old.synthetic_members == []


def test_options_audience_defaults_to_owner_and_normalizes() -> None:
    assert ApplyOptions().audience == "owner"
    options = ApplyOptions(
        audience="operator", owner_email=" Boss@X.io ",
        mapping=MemberMapping(allow_existing=["B@x.io", "b@x.io "]),
    )  # fmt: skip
    stored = attach_options(None, options)
    back = options_from_parameters(stored)
    assert back.audience == "operator" and back.owner_email == "boss@x.io"
    assert back.mapping.allow_existing == ["b@x.io"]
    for bad in (
        ApplyOptions(owner_email="nope"),
        ApplyOptions(mapping=MemberMapping(allow_existing=["x"])),
    ):
        with pytest.raises(MappingError):
            bad.normalized()
    assert options_from_parameters({"apply": {"audience": "owner"}}).audience == "owner"


async def _acting_scenario(
    db_session: AsyncSession, world: World, target: AsyncSession, options: ApplyOptions
) -> tuple[Scenario, UUID, UUID, str]:
    sc = await build(db_session, world, target, extras=False)
    email = next(r["email"] for r in await source_users(sc) if r["id"] == world.user_a)
    mine, acting = uuid4(), uuid4()

    async def prep(s: Scenario) -> None:
        await put(s.target, "users", id=mine, email=email.upper(), external_auth_id="ext-m",
                  organization_id=s.operator, display_name="Mine")  # fmt: skip
        await put(s.target, "users", id=acting, email="acting@example.com",
                  external_auth_id="ext-a", organization_id=s.operator)  # fmt: skip
        await s.target.commit()

    sc = await build(db_session, world, target, extras=False, options=options, prepare_target=prep)
    job = await job_row(target, sc.job_id)
    job.created_by_user_id = acting
    await target.commit()
    return sc, mine, acting, email


async def test_api_import_does_not_enrol_existing_users_without_consent(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc, mine, acting, email = await _acting_scenario(db_session, world, target, ApplyOptions())
    assert await sc.apply() == "completed"
    org = await imported(sc)
    assert await sc.count("organization_members", user_id=mine) == 0
    owners = await sc.rows("organization_members", organization_id=org, role="owner")
    assert acting in {m["user_id"] for m in owners} and mine not in {m["user_id"] for m in owners}
    assert await sc.count("organization_members", organization_id=org) == 2
    # the skipped member's rows belong to the acting owner
    doc = (await sc.rows("documents", id=world.doc_a2))[0]
    assert doc["uploaded_by_user_id"] == acting
    assert await sc.count("documents", uploaded_by_user_id=mine) == 0
    result = (await sc.job()).progress_json["result"]
    assert "invite_existing_users" in result["follow_ups"]
    assert result["members"]["skipped_existing"] == 1
    assert email.lower() not in str(result).lower()  # the skipped address is not listed


async def test_api_import_enrols_listed_users_and_never_as_owner(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc, mine, acting, email = await _acting_scenario(db_session, world, target, ApplyOptions())
    job = await job_row(target, sc.job_id)
    job.parameters_json = attach_options(
        job.parameters_json, ApplyOptions(mapping=MemberMapping(allow_existing=[email]))
    )
    await target.commit()
    assert await sc.apply() == "completed"
    org = await imported(sc)
    member = (await sc.rows("organization_members", organization_id=org, user_id=mine))[0]
    assert member["role"] == "admin"  # the archive said owner
    assert (await sc.rows("organization_members", organization_id=org, user_id=acting))[0][
        "role"
    ] == "owner"
    result = (await sc.job()).progress_json["result"]
    assert "invite_existing_users" not in result["follow_ups"]
    assert result["members"]["matched"] == 1


async def test_api_import_without_an_acting_user_is_refused(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False, options=ApplyOptions())
    assert await sc.apply() == "failed"
    job = await sc.job()
    assert "acting user" in job.error_message and job.target_organization_id is None
    assert await sc.count("organizations", id=sc.operator) == 1  # nothing else was created


async def test_operator_import_without_owner_is_refused_and_owner_can_be_named(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    emails = {r["id"]: r["email"] for r in await source_users(sc)}

    def demote(tables: dict[str, list[dict[str, Any]]]) -> None:
        for row in tables["organization_members"]:
            if row["user_id"] == str(world.user_shared):
                row["role"] = "member"

    owner_dropped = ApplyOptions(
        audience="operator",
        mapping=MemberMapping(members={emails[world.user_a]: None}, reassign_to=emails[world.user_shared]),
    )  # fmt: skip
    sc = await build(db_session, world, target, extras=False, options=owner_dropped, edit=demote)
    assert await sc.apply() == "failed"
    assert "without owner" in (await sc.job()).error_message
    named = ApplyOptions(
        audience="operator", owner_email=emails[world.user_shared],
        mapping=owner_dropped.mapping,
    )  # fmt: skip
    sc = await build(db_session, world, target, extras=False, options=named, edit=demote)
    assert await sc.apply() == "completed"
    org = await imported(sc)
    owners = await sc.rows("organization_members", organization_id=org, role="owner")
    assert [m["user_id"] for m in owners] == [world.user_shared]
    assert await sc.count("users", organization_id=org, id=world.user_a) == 0
