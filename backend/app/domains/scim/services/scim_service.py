from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.owner_changes import pause_all_of
from app.auth.session_repository import AuthSessionRepository
from app.domains.scim.services.scim_filters import ScimFilter
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization_member import OrganizationMember
from app.models.user import User

_TOKEN_BYTES = 32  # 64-char hex token
MAX_PAGE_SIZE = 200
SCIM_REVOKE_REASON = "scim_deprovisioned"
_session_repository = AuthSessionRepository()


class ScimConflict(Exception):
    """A uniqueness conflict (``409``, ``scimType: uniqueness``)."""


class ScimInvalidValue(Exception):
    """A value the server cannot store (``400``, ``scimType: invalidValue``)."""


def _generate_token() -> str:
    return secrets.token_hex(_TOKEN_BYTES)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _token_hint(raw_token: str) -> str:
    return raw_token[-4:]


def _normalize_uuid(value: UUID | str) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _is_email_unique_violation(exc: IntegrityError) -> bool:
    """The unique index on ``users.email`` (PostgreSQL ``uq_users_email``, SQLite text)."""
    text = str(exc.orig).lower()
    return "uq_users_email" in text or "users.email" in text


async def _flush_email_change(db: AsyncSession, apply: Callable[[], None]) -> None:
    """Apply an email change in a savepoint; a concurrent claim answers ``ScimConflict``.

    ``email_taken`` runs before the write, so two concurrent requests for one address can
    both pass it; the unique index then refuses the second (1.0.0, B1). Pending changes are
    flushed before the savepoint opens, so only the email write is rolled back.
    """
    try:
        async with db.begin_nested():
            apply()
            await db.flush()
    except IntegrityError as exc:
        if not _is_email_unique_violation(exc):
            raise
        raise ScimConflict("userName is already in use") from None


class SCIMService:
    # ── Config management ─────────────────────────────────────────────────────

    async def get_config(self, db: AsyncSession, *, organization_id: UUID) -> OrgSCIMConfig | None:
        organization_uuid = _normalize_uuid(organization_id)
        result = await db.execute(
            select(OrgSCIMConfig).where(OrgSCIMConfig.organization_id == organization_uuid)
        )
        return result.scalar_one_or_none()

    async def get_config_by_token_hash(
        self, db: AsyncSession, *, token_hash: str
    ) -> OrgSCIMConfig | None:
        result = await db.execute(
            select(OrgSCIMConfig).where(
                OrgSCIMConfig.token_hash == token_hash,
                OrgSCIMConfig.enabled.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def enable(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        actor_id: UUID | None,
    ) -> tuple[OrgSCIMConfig, str]:
        """Enable SCIM and generate a new bearer token. Returns (config, raw_token)."""
        organization_uuid = _normalize_uuid(organization_id)
        actor_uuid = _normalize_uuid(actor_id) if actor_id is not None else None
        raw_token = _generate_token()
        existing = await self.get_config(db, organization_id=organization_uuid)

        if existing is None:
            config = OrgSCIMConfig(
                organization_id=organization_uuid,
                enabled=True,
                token_hash=_hash_token(raw_token),
                token_hint=_token_hint(raw_token),
                created_by_id=actor_uuid,
                updated_by_id=actor_uuid,
            )
            db.add(config)
        else:
            config = existing
            config.enabled = True
            config.token_hash = _hash_token(raw_token)
            config.token_hint = _token_hint(raw_token)
            config.updated_by_id = actor_uuid

        await db.flush()
        await db.refresh(config)
        return config, raw_token

    async def rotate_token(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        actor_id: UUID | None,
    ) -> tuple[OrgSCIMConfig, str]:
        """Rotate the SCIM bearer token. Returns (config, new_raw_token)."""
        organization_uuid = _normalize_uuid(organization_id)
        actor_uuid = _normalize_uuid(actor_id) if actor_id is not None else None
        config = await self.get_config(db, organization_id=organization_uuid)
        if config is None:
            raise ValueError("SCIM is not configured for this organization.")
        raw_token = _generate_token()
        config.token_hash = _hash_token(raw_token)
        config.token_hint = _token_hint(raw_token)
        config.updated_by_id = actor_uuid
        await db.flush()
        await db.refresh(config)
        return config, raw_token

    async def disable(self, db: AsyncSession, *, organization_id: UUID) -> bool:
        organization_uuid = _normalize_uuid(organization_id)
        config = await self.get_config(db, organization_id=organization_uuid)
        if config is None:
            return False
        await db.delete(config)
        await db.flush()
        return True

    # ── SCIM user operations ──────────────────────────────────────────────────
    # Every lookup is scoped to the SCIM organisation: the user's home organisation is the
    # SCIM organisation and the user holds a membership there (0.9.0, R09-10). A token of
    # organisation A never reads or changes a user of organisation B.

    @staticmethod
    def _scoped(organization_uuid: UUID) -> Select[tuple[User]]:
        return (
            select(User)
            .join(
                OrganizationMember,
                and_(
                    OrganizationMember.user_id == User.id,
                    OrganizationMember.organization_id == organization_uuid,
                ),
            )
            .where(User.organization_id == organization_uuid)
        )

    async def list_users(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        start_index: int = 1,
        count: int = 100,
        filter_email: str | None = None,
        scim_filter: ScimFilter | None = None,
    ) -> tuple[list[User], int]:
        """Return ``(page, total)``; ``total`` counts every match of the filter."""
        organization_uuid = _normalize_uuid(organization_id)
        query = self._scoped(organization_uuid)
        if filter_email and scim_filter is None:
            scim_filter = ScimFilter(attribute="userName", value=filter_email)
        if scim_filter is not None:
            if scim_filter.attribute == "externalId":
                query = query.where(User.scim_external_id == scim_filter.value)
            else:
                query = query.where(User.email == scim_filter.value.strip().lower())
        total = int(
            (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
        )
        page_size = max(0, min(count, MAX_PAGE_SIZE))
        if page_size == 0:
            return [], total
        paginated = (
            query.order_by(User.created_at, User.id)
            .offset(max(0, start_index - 1))
            .limit(page_size)
        )
        users_result = await db.execute(paginated)
        return list(users_result.scalars().all()), total

    async def get_user(
        self, db: AsyncSession, *, scim_id: str, organization_id: UUID
    ) -> User | None:
        """Look a user up by Rudix id (the SCIM ``id``), then by ``externalId`` (older links)."""
        organization_uuid = _normalize_uuid(organization_id)
        try:
            user_uuid: UUID | None = UUID(scim_id)
        except ValueError:
            user_uuid = None
        if user_uuid is not None:
            result = await db.execute(self._scoped(organization_uuid).where(User.id == user_uuid))
            user = result.scalar_one_or_none()
            if user is not None:
                return user
        return await self.get_user_by_scim_id(
            db, scim_external_id=scim_id, organization_id=organization_uuid
        )

    async def get_user_by_scim_id(
        self,
        db: AsyncSession,
        *,
        scim_external_id: str,
        organization_id: UUID,
    ) -> User | None:
        organization_uuid = _normalize_uuid(organization_id)
        result = await db.execute(
            self._scoped(organization_uuid)
            .where(User.scim_external_id == scim_external_id)
            .order_by(User.created_at)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_user_by_email(
        self,
        db: AsyncSession,
        *,
        email: str,
        organization_id: UUID,
    ) -> User | None:
        organization_uuid = _normalize_uuid(organization_id)
        result = await db.execute(
            select(User).where(
                User.email == email.strip().lower(),
                User.organization_id == organization_uuid,
            )
        )
        return result.scalar_one_or_none()

    async def email_taken(
        self, db: AsyncSession, *, email: str, exclude_user_id: UUID | None = None
    ) -> bool:
        """Whether another user (any organisation) already has this address."""
        query = select(User.id).where(User.email == email.strip().lower())
        if exclude_user_id is not None:
            query = query.where(User.id != exclude_user_id)
        return (await db.execute(query.limit(1))).scalar_one_or_none() is not None

    async def _ensure_membership(
        self, db: AsyncSession, *, user: User, organization_id: UUID
    ) -> None:
        result = await db.execute(
            select(OrganizationMember.id).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user.id,
            )
        )
        if result.scalar_one_or_none() is None:
            db.add(
                OrganizationMember(
                    organization_id=organization_id,
                    user_id=user.id,
                    role=OrganizationRole.member.value,
                )
            )
            await db.flush()

    async def provision_user(
        self,
        db: AsyncSession,
        *,
        organization_id: UUID,
        scim_external_id: str,
        email: str,
        display_name: str | None,
        is_active: bool,
        config: OrgSCIMConfig,
    ) -> User:
        """Create a user, or link an existing user of this organisation (``ScimConflict`` else)."""
        organization_uuid = _normalize_uuid(organization_id)
        clean_email = email.strip().lower()
        if "@" not in clean_email:
            raise ScimInvalidValue("userName must be an email address")
        existing = await self.get_user_by_email(
            db, email=clean_email, organization_id=organization_uuid
        )
        if existing is not None:
            # Link the existing user of this organisation (kept from F161).
            existing.scim_external_id = scim_external_id
            existing.provisioned_by = "scim"
            if display_name:
                existing.display_name = display_name
            await self._ensure_membership(db, user=existing, organization_id=organization_uuid)
            await self.set_active(db, user=existing, is_active=is_active, config=config)
            await db.flush()
            await db.refresh(existing)
            return existing
        if await self.email_taken(db, email=clean_email):
            raise ScimConflict("userName is already in use")

        user = User(
            organization_id=organization_uuid,
            external_auth_id=f"scim:{organization_uuid}:{uuid4().hex}",
            email=clean_email,
            display_name=display_name,
            is_active=is_active,
            provisioned_by="scim",
            scim_external_id=scim_external_id,
        )
        await _flush_email_change(db, lambda: db.add(user))
        await self._ensure_membership(db, user=user, organization_id=organization_uuid)

        config.provisioned_count = (config.provisioned_count or 0) + 1
        config.last_sync_at = datetime.now(UTC)
        config.last_sync_error = None

        await db.refresh(user)
        return user

    async def set_active(
        self, db: AsyncSession, *, user: User, is_active: bool, config: OrgSCIMConfig
    ) -> None:
        """Change ``is_active``; deactivation revokes every session of the user."""
        was_active = user.is_active
        user.is_active = is_active
        if was_active and not is_active:
            config.deprovisioned_count = (config.deprovisioned_count or 0) + 1
            await self.revoke_sessions(db, user=user)
            await self._pause_automations(db, user=user, config=config)
        elif not was_active and is_active:
            config.provisioned_count = (config.provisioned_count or 0) + 1

    async def revoke_sessions(self, db: AsyncSession, *, user: User) -> int:
        """Revoke the user's refresh sessions; cached principals are dropped on commit."""
        return await _session_repository.mark_user_sessions_revoked(
            db, user_id=user.id, revoked_at=datetime.now(UTC), reason=SCIM_REVOKE_REASON
        )

    async def update_user(
        self,
        db: AsyncSession,
        *,
        user: User,
        display_name: str | None,
        is_active: bool,
        config: OrgSCIMConfig,
        email: str | None = None,
        external_id: str | None = None,
        set_display_name: bool = True,
    ) -> User:
        """Update a SCIM-managed user; a new email must be free (``ScimConflict``)."""
        new_email: str | None = None
        if email is not None:
            clean_email = email.strip().lower()
            if "@" not in clean_email:
                raise ScimInvalidValue("userName must be an email address")
            if clean_email != user.email:
                if await self.email_taken(db, email=clean_email, exclude_user_id=user.id):
                    raise ScimConflict("userName is already in use")
                new_email = clean_email
        if new_email is not None:

            def _set_email() -> None:
                user.email = new_email

            await _flush_email_change(db, _set_email)
        if external_id is not None:
            user.scim_external_id = external_id
        if set_display_name:
            user.display_name = display_name
        await self.set_active(db, user=user, is_active=is_active, config=config)

        config.last_sync_at = datetime.now(UTC)
        config.last_sync_error = None

        await db.flush()
        await db.refresh(user)
        return user

    async def _pause_automations(
        self, db: AsyncSession, *, user: User, config: OrgSCIMConfig
    ) -> None:
        """AU-12: in the same transaction, so nothing runs for a person who left."""
        await pause_all_of(
            db, organization_id=config.organization_id, user_id=user.id, now=datetime.now(UTC)
        )

    async def deprovision_user(
        self,
        db: AsyncSession,
        *,
        user: User,
        config: OrgSCIMConfig,
    ) -> None:
        """SCIM DELETE: deactivate, remove the membership, revoke every session."""
        user.is_active = False
        await self.revoke_sessions(db, user=user)
        await self._pause_automations(db, user=user, config=config)

        result = await db.execute(
            select(OrganizationMember).where(
                and_(
                    OrganizationMember.organization_id == config.organization_id,
                    OrganizationMember.user_id == user.id,
                )
            )
        )
        membership = result.scalar_one_or_none()
        if membership is not None:
            await db.delete(membership)

        config.deprovisioned_count = (config.deprovisioned_count or 0) + 1
        config.last_sync_at = datetime.now(UTC)
        config.last_sync_error = None

        await db.flush()

    def authenticate_scim_request(self, authorization_header: str | None) -> str | None:
        """Extract and hash the Bearer token from an Authorization header.
        Returns the SHA-256 hex digest or None if header is missing/malformed.
        """
        if not authorization_header:
            return None
        parts = authorization_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        raw_token = parts[1].strip()
        if not raw_token:
            return None
        return _hash_token(raw_token)
