"""Stable pseudonyms for actors in lists and charts (D27).

Keyed with the application secret and the organization, so a label cannot be computed from a
user id by a reader of the list, and the same person has different labels in two
organizations. Rotating ``APP_AUTH_SECRET`` changes every label.
"""

from __future__ import annotations

import hashlib
import hmac
from uuid import UUID

from app.core.config import settings


def actor_label(organization_id: UUID, user_id: UUID | None) -> str | None:
    if user_id is None:
        return None
    key = settings.app_auth_secret.get_secret_value().encode("utf-8")
    message = b"ai-security-actor:" + organization_id.bytes + user_id.bytes
    return "User-" + hmac.new(key, message, hashlib.sha256).hexdigest()[:10].upper()
