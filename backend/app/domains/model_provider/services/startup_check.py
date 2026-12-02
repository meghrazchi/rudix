"""Startup guard for stored model credentials (1.1.0, R11-02).

Staging and production must not boot with an empty ``MODEL_CREDENTIAL_ENCRYPTION_KEYS``
ring while organizations already hold encrypted provider keys: every decrypt would fail
later, at request time. The check never falls back to ``APP_AUTH_SECRET``.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError

from app.core.settings.enums import Environment
from app.db import session as db_session_module
from app.models.provider_credential import OrgProviderCredential

logger = logging.getLogger(__name__)

_ENFORCED = {Environment.staging, Environment.production}


class CredentialKeyRingMissingError(RuntimeError):
    """Stored credentials exist but no encryption key ring is configured."""


async def ensure_key_ring_for_stored_credentials() -> None:
    """Raise when the ring is empty in staging/production and any credential row exists.

    Uses the maintenance session (BYPASSRLS when ``DATABASE_MAINTENANCE_URL`` is set) so
    every organization's rows are visible. A database error is logged and skipped: the
    table may not be migrated yet, and the API reports database health through ``/ready``.
    Only the API lifespan runs this guard; Celery workers do not (documented deviation from
    the plan's settings-validator placement, which cannot query the database). A missing
    ``DATABASE_MAINTENANCE_URL`` is warned about because strict RLS hides rows from the
    application role.
    """
    from app.core.config import settings

    if settings.environment not in _ENFORCED:
        return
    if settings.model_credential_encryption_keys is not None:
        return
    if settings.database_maintenance_url is None:
        logger.warning("startup.credential_key_check_no_maintenance_url")
    try:
        async with db_session_module.maintenance_session() as session:
            found = (await session.execute(select(OrgProviderCredential.id).limit(1))).first()
    except ProgrammingError as exc:
        # Table not migrated yet: nothing can be stored, so there is nothing to protect.
        logger.warning(
            "startup.credential_key_check_table_missing", extra={"error": exc.__class__.__name__}
        )
        return
    except Exception as exc:
        logger.warning(
            "startup.credential_key_check_skipped", extra={"error": exc.__class__.__name__}
        )
        return
    if found is not None:
        raise CredentialKeyRingMissingError(
            "Organization model credentials are stored but MODEL_CREDENTIAL_ENCRYPTION_KEYS "
            "is empty; set the key ring before starting."
        )
