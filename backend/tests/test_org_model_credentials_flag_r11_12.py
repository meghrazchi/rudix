"""The ``org_model_credentials`` flag is operator-only (1.1.0, R11-12 review).

- the organization admin feature-flag API refuses to set or clear it (safe ``403``), for
  owners and admins alike, and still lists it;
- ``scripts/org_model_credentials_flag.py`` seeds and clears it per organization or for every
  existing organization, idempotently, with counts only and an audit row per change.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_feature_flags_f159 import (
    _auth,
    _seed_principal,
    ff_client,  # noqa: F401  (fixture)
)

from app.auth.token_codec import create_app_access_token
from app.domains.admin.services.feature_flag_service import (
    OPERATOR_ONLY_FLAGS,
    FeatureFlagService,
    OperatorOnlyFlagError,
)
from app.models.enums import OrganizationRole
from app.models.feature_flags import OrgFeatureFlagOverride
from app.models.organization import Organization
from app.models.usage import AuditLog

FLAG = "org_model_credentials"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "org_model_credentials_flag.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("org_model_credentials_flag", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


# --- the organization admin API ---------------------------------------------------------


@pytest.mark.parametrize("role", [OrganizationRole.owner, OrganizationRole.admin])
async def test_org_admins_cannot_set_or_clear_the_flag(
    ff_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    role: OrganizationRole,
) -> None:
    user, org = await _seed_principal(db_session, role=role)
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    headers = _auth(token=token, organization_id=str(org.id))
    url = f"/api/v1/admin/feature-flags/{FLAG}"

    put = await ff_client.put(url, headers=headers, json={"enabled": True})
    assert put.status_code == 403
    assert put.json()["detail"] == "This feature flag is managed by the platform operator"
    delete = await ff_client.delete(url, headers=headers)
    assert delete.status_code == 403
    assert "Traceback" not in delete.text

    overrides = await db_session.execute(
        select(OrgFeatureFlagOverride).where(OrgFeatureFlagOverride.organization_id == org.id)
    )
    assert list(overrides.scalars()) == []
    # Still listed (read-only), and other flags stay settable.
    listed = await ff_client.get("/api/v1/admin/feature-flags", headers=headers)
    assert FLAG in {flag["name"] for flag in listed.json()["flags"]}
    other = await ff_client.put(
        "/api/v1/admin/feature-flags/evaluations", headers=headers, json={"enabled": False}
    )
    assert other.status_code == 200


async def test_service_refuses_operator_only_flags_unless_allowed(
    db_session: AsyncSession,
) -> None:
    assert FLAG in OPERATOR_ONLY_FLAGS
    org = Organization(name="R1112 svc", slug=f"r1112-svc-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    service = FeatureFlagService()
    with pytest.raises(OperatorOnlyFlagError, match="platform operator"):
        await service.set_flag(
            db_session,
            organization_id=org.id,
            flag_name=FLAG,
            enabled=True,
            reason=None,
            overridden_by_user_id=None,
        )
    with pytest.raises(OperatorOnlyFlagError):
        await service.clear_flag(db_session, organization_id=org.id, flag_name=FLAG)
    with pytest.raises(ValueError, match="Unknown feature flag"):
        await service.clear_flag(db_session, organization_id=org.id, flag_name="nope")
    result = await service.set_flag(
        db_session,
        organization_id=org.id,
        flag_name=FLAG,
        enabled=True,
        reason=None,
        overridden_by_user_id=None,
        allow_operator_only=True,
    )
    assert result.flag.enabled is True


# --- the operator script ----------------------------------------------------------------


def _factory(session: AsyncSession) -> object:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return factory


async def _orgs(session: AsyncSession, count: int) -> list[UUID]:
    orgs = [
        Organization(name=f"R1112 {i}", slug=f"r1112-{i}-{uuid4().hex[:8]}") for i in range(count)
    ]
    session.add_all(orgs)
    await session.commit()
    return [org.id for org in orgs]


async def _overrides(session: AsyncSession) -> dict[UUID, bool]:
    session.expire_all()
    rows = await session.execute(
        select(OrgFeatureFlagOverride).where(OrgFeatureFlagOverride.flag_name == FLAG)
    )
    return {row.organization_id: row.enabled for row in rows.scalars()}


async def _run(session: AsyncSession, *argv: str) -> tuple[int, list[str]]:
    out: list[str] = []
    code = await script.run(
        script.parse_args(list(argv)), session_factory=_factory(session), out=out.append
    )
    return code, out


async def test_script_seeds_every_existing_organization_idempotently(
    db_session: AsyncSession,
) -> None:
    first, second, third = await _orgs(db_session, 3)
    # An organization already turned on keeps its override.
    assert await _run(db_session, "seed", "--organization-id", str(third), "--value", "true") == (
        0,
        ["created=1 updated=0 cleared=0 unchanged=0 missing=0"],
    )

    code, out = await _run(db_session, "seed", "--all-existing")
    assert code == 0 and out == ["created=2 updated=0 cleared=0 unchanged=1 missing=0"]
    assert await _overrides(db_session) == {first: False, second: False, third: True}
    code, out = await _run(db_session, "seed", "--all-existing")
    assert out == ["created=0 updated=0 cleared=0 unchanged=3 missing=0"]

    # One organization on, then the same again (unchanged), then off.
    code, out = await _run(db_session, "seed", "--organization-id", str(first), "--value", "true")
    assert out == ["created=0 updated=1 cleared=0 unchanged=0 missing=0"]
    _, out = await _run(db_session, "seed", "--organization-id", str(first), "--value", "TRUE")
    assert out == ["created=0 updated=0 cleared=0 unchanged=1 missing=0"]
    assert (await _overrides(db_session))[first] is True

    audit = await db_session.execute(
        select(AuditLog).where(AuditLog.organization_id == first, AuditLog.user_id.is_(None))
    )
    rows = list(audit.scalars())
    assert [row.action for row in rows].count("admin.feature_flag.override.set") == 2
    assert all((row.metadata_json or {}).get("source") == "operator_script" for row in rows)


async def test_script_clears_and_reports_unknown_organizations(
    db_session: AsyncSession,
) -> None:
    first, _ = await _orgs(db_session, 2)
    await _run(db_session, "seed", "--all-existing")

    code, out = await _run(db_session, "clear", "--organization-id", str(first))
    assert code == 0 and out == ["created=0 updated=0 cleared=1 unchanged=0 missing=0"]
    _, out = await _run(db_session, "clear", "--organization-id", str(first))
    assert out == ["created=0 updated=0 cleared=0 unchanged=1 missing=0"]
    _, out = await _run(db_session, "clear", "--all-existing")
    assert out == ["created=0 updated=0 cleared=1 unchanged=1 missing=0"]
    assert await _overrides(db_session) == {}

    code, out = await _run(db_session, "seed", "--organization-id", str(uuid4()))
    assert code == 1 and out == ["created=0 updated=0 cleared=0 unchanged=0 missing=1"]


def test_script_arguments_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.session import maintenance_session

    args = script.parse_args(["seed", "--all-existing"])
    assert args.value is False and args.organization_id is None
    with pytest.raises(SystemExit):
        script.parse_args(["seed"])  # a target is required
    with pytest.raises(SystemExit):
        script.parse_args(["seed", "--all-existing", "--organization-id", str(uuid4())])
    with pytest.raises(SystemExit):
        script.parse_args(["seed", "--all-existing", "--value", "maybe"])
    default = inspect.signature(script.run).parameters["session_factory"].default
    assert default is maintenance_session

    seen: list[object] = []

    async def fake_run(args: object) -> int:
        seen.append(args)
        return 0

    monkeypatch.setattr(script, "run", fake_run)
    assert script.main(["clear", "--all-existing"]) == 0 and len(seen) == 1
