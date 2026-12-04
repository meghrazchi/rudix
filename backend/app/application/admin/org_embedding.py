"""Owner workflow: read and change the organization's embedding model (1.1.0, R11-08).

Both operations exist only while organization keys are on for the organization
(``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` and the F159 flag ``org_model_credentials``);
otherwise they report ``not_found``. A change commits the new ``building`` generation and
its ``vector_index.org_build`` dispatch in one transaction (transactional outbox), so the
re-embed job runs exactly when the generation exists. A superseded build gets a
``vector_index.org_purge`` dispatch in the same transaction; the purge task waits out the
grace period before it deletes the superseded build's points.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.vector_index.schemas.org_embedding import (
    OrgEmbeddingChangeRequest,
    OrgEmbeddingChangeResponse,
    OrgEmbeddingStatusResponse,
)
from app.domains.vector_index.services import org_embedding_service, org_index_service
from app.domains.vector_index.services.org_embedding_service import OrgEmbeddingChangeError

logger = get_logger("vector_index.org")

BUILD_TASK_NAME = "vector_index.org_build"
PURGE_TASK_NAME = "vector_index.org_purge"


async def _require_enabled(session: AsyncSession, organization_id: UUID) -> None:
    from app.domains.admin.services.feature_flag_service import FeatureFlagService
    from app.domains.ai.providers.credential_resolver import ORG_MODEL_CREDENTIALS_FLAG

    if not settings.feature_enable_org_model_credentials:
        raise OrgEmbeddingChangeError("not_found", status_code=404)
    enabled = await FeatureFlagService().is_enabled(
        session, organization_id=organization_id, flag_name=ORG_MODEL_CREDENTIALS_FLAG
    )
    if not enabled:
        raise OrgEmbeddingChangeError("not_found", status_code=404)


async def get_status(session: AsyncSession, *, organization_id: UUID) -> OrgEmbeddingStatusResponse:
    await _require_enabled(session, organization_id)
    return await org_embedding_service.embedding_status(session, organization_id=organization_id)


async def change_embedding(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    body: OrgEmbeddingChangeRequest,
) -> OrgEmbeddingChangeResponse:
    await _require_enabled(session, organization_id)
    try:
        row = await org_embedding_service.request_change(
            session,
            organization_id=organization_id,
            provider=body.provider,
            model=body.model,
            actor_user_id=actor_user_id,
        )
        if row is not None:
            await outbox.enqueue(
                session,
                organization_id=organization_id,
                task_name=BUILD_TASK_NAME,
                kwargs={"organization_id": str(organization_id), "generation_id": str(row.id)},
                queue=settings.celery_queue_documents_reindex,
                dedupe_key=f"org-embedding-build:{row.id}",
            )
        for failed in await org_embedding_service.awaiting_purge(
            session, organization_id=organization_id
        ):
            await outbox.enqueue(
                session,
                organization_id=organization_id,
                task_name=PURGE_TASK_NAME,
                kwargs={"organization_id": str(organization_id)},
                queue=settings.celery_task_default_queue,
                dedupe_key=f"org-embedding-purge:{failed.id}",
            )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise OrgEmbeddingChangeError("change_in_progress", status_code=409) from exc
    except OrgEmbeddingChangeError:
        await session.rollback()
        raise
    org_index_service.registry.invalidate(organization_id)
    await outbox.publish_after_commit(session)
    if row is None:
        chosen = org_embedding_service.validate_choice(body.provider, body.model)
        logger.info(
            "vector_index.org.change_unchanged",
            organization_id=str(organization_id),
            provider=chosen.provider,
        )
        return OrgEmbeddingChangeResponse(
            status="unchanged",
            provider=chosen.provider,
            model=chosen.model,
            vector_size=chosen.vector_size,
        )
    logger.info(
        "vector_index.org.change_requested",
        organization_id=str(organization_id),
        provider=row.embedding_provider,
        model=row.embedding_model,
        generation=row.generation,
    )
    return OrgEmbeddingChangeResponse(
        status="building",
        generation=row.generation,
        provider=row.embedding_provider,
        model=row.embedding_model,
        vector_size=row.vector_size,
    )
