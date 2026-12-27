""" "Check connection": sign in, list one page, read one item, and say what does not work.

Nothing is stored except a renewed token, which every sign-in with an expired token stores.
Titles, texts, ids, and tokens stay out of the answer and the logs.
"""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.credential_vault import ConnectorCredentialError
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorOAuthLifecycleService,
    OAuthLifecycleError,
    OAuthRefreshUnavailableError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.setup import ConnectionNotReadyError, ConnectorSetupService
from app.domains.connectors.services.setup_schema import missing_settings
from app.domains.connectors.services.sync.common import FILE_ITEM_TYPES
from app.domains.connectors.services.sync.errors import describe
from app.domains.connectors.services.sync.fetcher import provider_source_id
from app.models.connector_sync import ConnectorSyncJob
from app.models.enums import ConnectorSyncJobStatus

StepName = Literal["sign_in", "list", "read"]
StepStatus = Literal["ok", "failed", "skipped"]

_STEPS: tuple[StepName, ...] = ("sign_in", "list", "read")
_PAGE_SIZE = 5
# Some sources start with empty pages (one per project, or one that only sets a marker).
_MAX_PAGES = 3
_logger = get_logger("connectors.check")


@dataclass(frozen=True)
class CheckStep:
    name: StepName
    status: StepStatus
    code: str
    message: str


class _StepFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def _limited[T](call: Awaitable[T]) -> T:
    """The provider's answer within the step's time, or a plain reason."""
    try:
        return await with_deadline(call, settings.connector_check_timeout_seconds)
    except ConnectorRateLimitError as exc:
        raise _StepFailed("rate_limit", "The source is busy. Try again later.") from exc
    except Exception as exc:
        raise _StepFailed(*describe(exc)) from exc


class ConnectionCheckService:
    def __init__(self, setup: ConnectorSetupService) -> None:
        self.setup = setup

    async def check(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        lifecycle: ConnectorOAuthLifecycleService,
    ) -> list[CheckStep]:
        """The steps up to the first that failed; the ones after it are skipped. Raises
        ``ConnectionNotReadyError`` for a connection of another organization."""
        connection = await self.setup.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None:
            raise ConnectionNotReadyError("connector connection not found")
        steps: list[CheckStep] = []
        try:
            registration, credential = await self._sign_in(
                session, organization_id, connection_id, lifecycle
            )
            steps.append(CheckStep("sign_in", "ok", "signed_in", "The sign-in works."))
            adapter = self.setup.adapter_registry.require(registration.key)
            source_id = await self._source_id(session, organization_id, connection_id)
            # The calls below can be slow: give the database connection back first.
            await session.commit()
            items = await _limited(
                self._first_items(adapter, credential, organization_id, connection_id, source_id)
            )
            found = "items_found" if items else "nothing_found"
            message = "The source lists items." if items else "The source has nothing to sync yet."
            steps.append(CheckStep("list", "ok", found, message))
            steps.append(await self._read(adapter, credential, items))
        except _StepFailed as failed:
            steps.append(CheckStep(_STEPS[len(steps)], "failed", failed.code, str(failed)))
        steps.extend(
            CheckStep(name, "skipped", "not_reached", "Not checked.")
            for name in _STEPS[len(steps) :]
        )
        _logger.info(
            "connector.check.finished",
            organization_id=str(organization_id),
            connection_id=str(connection_id),
            outcome={step.name: step.code for step in steps},
        )
        return steps

    async def _sign_in(
        self,
        session: AsyncSession,
        organization_id: UUID,
        connection_id: UUID,
        lifecycle: ConnectorOAuthLifecycleService,
    ) -> tuple[ProviderRegistration, dict[str, Any]]:
        try:
            registration, credential = await self.setup.credential_for_call(
                session,
                organization_id=organization_id,
                connection_id=connection_id,
                lifecycle=lifecycle,
            )
        except OAuthRefreshUnavailableError as exc:
            raise _StepFailed(
                "source_unavailable", "The source did not answer. Try again later."
            ) from exc
        except (ConnectionNotReadyError, ConnectorCredentialError, OAuthLifecycleError) as exc:
            # Keep what the refresh wrote about the credential.
            await session.commit()
            raise _StepFailed("auth_error", "Sign in to the source again.") from exc
        if missing_settings(registration, credential):
            raise _StepFailed("setup_incomplete", "Choose what to sync first.")
        return registration, credential

    async def _source_id(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> str | None:
        """The source of the first schedule, as a sync would ask for it."""
        job = await session.scalar(
            select(ConnectorSyncJob)
            .options(selectinload(ConnectorSyncJob.external_source))
            .where(
                ConnectorSyncJob.organization_id == organization_id,
                ConnectorSyncJob.connection_id == connection_id,
                ConnectorSyncJob.status != ConnectorSyncJobStatus.disabled.value,
            )
            .order_by(ConnectorSyncJob.created_at)
            .limit(1)
        )
        return provider_source_id(job) if job is not None else None

    @staticmethod
    async def _first_items(
        adapter: Any,
        credential: dict[str, Any],
        organization_id: UUID,
        connection_id: UUID,
        source_id: str | None,
    ) -> list[Any]:
        cursor: dict[str, Any] = {}
        for _ in range(_MAX_PAGES):
            page = await adapter.list_items(
                organization_id=str(organization_id),
                connection_id=str(connection_id),
                external_source_id=None,
                provider_source_id=source_id,
                decrypted_credential=credential,
                cursor=cursor,
                page_size=_PAGE_SIZE,
            )
            if page.items or not page.next_cursor:
                return list(page.items)
            cursor = dict(page.next_cursor)
        return []

    @staticmethod
    async def _read(adapter: Any, credential: dict[str, Any], items: list[Any]) -> CheckStep:
        item = next((item for item in items if item.item_type in FILE_ITEM_TYPES), None)
        if item is None:
            return CheckStep("read", "skipped", "nothing_to_read", "There was nothing to read.")
        try:
            await _limited(
                adapter.download_file_content(
                    provider_item_id=item.provider_item_id,
                    mime_type=item.mime_type,
                    decrypted_credential=credential,
                )
            )
        except _StepFailed as failed:
            if not isinstance(failed.__cause__, ConnectorContentError):
                raise
            # One item in a format that cannot be read says nothing about the connection.
            return CheckStep("read", "ok", "item_not_readable", "The first item has no text.")
        return CheckStep("read", "ok", "item_read", "An item could be read.")
