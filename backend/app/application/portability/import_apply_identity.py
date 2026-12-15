"""Identity step of the apply job: plan the member mapping, create the users (R17-08).

Split from ``import_apply`` to keep that module small. The plan is computed once and stored in
the checkpoint; a resumed run reads it back. Users and the owner membership are inserted in one
transaction under the new organization.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from sqlalchemy import func, select

from app.db.tenant_context import bind_session_tenant
from app.domains.portability.services.apply.env import ApplyEnv
from app.domains.portability.services.apply.identity import (
    IdentityResult,
    identity_from_json,
    identity_to_json,
    plan_identity,
)
from app.domains.portability.services.apply.progress import ApplyState
from app.domains.portability.services.apply.stream import Prepared
from app.domains.portability.services.apply.writer import insert_rows

if TYPE_CHECKING:
    from app.application.portability.import_apply import Claimed


async def lookup_emails(env: ApplyEnv, emails: list[str]) -> dict[str, UUID]:
    users = env.tables["users"]
    found: dict[str, UUID] = {}
    async with env.read_factory() as session:
        for start in range(0, len(emails), 500):
            lowered = func.lower(users.c.email)
            rows = await session.execute(
                select(users.c.id, lowered).where(lowered.in_(emails[start : start + 500]))
            )
            found.update({email: uid for uid, email in rows})
    return found


async def lookup_ids(env: ApplyEnv, ids: list[UUID]) -> set[UUID]:
    users = env.tables["users"]
    found: set[UUID] = set()
    async with env.read_factory() as session:
        for start in range(0, len(ids), 500):
            rows = await session.execute(
                select(users.c.id).where(users.c.id.in_(ids[start : start + 500]))
            )
            found |= {r[0] for r in rows}
    return found


async def plan(
    env: ApplyEnv, claimed: Claimed, prepared: Prepared, new_org: UUID
) -> IdentityResult:
    """Plan the member mapping once; a resumed run reads it back from the checkpoint."""
    state = claimed.state
    if state.identity:
        return identity_from_json(state.identity)
    result = await plan_identity(
        prepared.users,
        prepared.members,
        claimed.options.mapping,
        new_org=new_org,
        lookup=lambda emails: lookup_emails(env, emails),
        id_lookup=lambda ids: lookup_ids(env, ids),
        stored_avatars=prepared.stored_avatar_users(),
        audience=claimed.options.audience,
        acting_user=claimed.acting_user,
        owner_email=claimed.options.owner_email,
    )
    state.identity = identity_to_json(result)
    return result


async def insert_users(
    env: ApplyEnv, new_org: UUID, result: IdentityResult, state: ApplyState
) -> None:
    if "identity" in state.steps_done:
        return
    from app.domains.portability.services.apply.reissue import fresh_value

    users = env.tables["users"]
    rows = [
        {**row, "external_auth_id": fresh_value("users", users.c.external_auth_id)}
        for row in result.create_rows
    ]
    owners = [
        {
            "id": uuid5(new_org, f"member:{user}"),
            "organization_id": new_org,
            "user_id": user,
            "role": result.role_overrides[user],
        }
        for user in result.synthetic_members
    ]
    async with env.session_factory() as session:
        bind_session_tenant(session, new_org)
        await insert_rows(session, users, rows)
        await insert_rows(session, env.tables["organization_members"], owners)
        await session.commit()
    state.steps_done.append("identity")
