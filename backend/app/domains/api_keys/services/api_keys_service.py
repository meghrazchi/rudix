from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime

from app.domains.api_keys.schemas.api_keys import ApiKeyCreatedResponse, ApiKeyResponse
from app.models.api_key import ApiKey
from app.models.permissions import PermissionType

_KEY_PREFIX = "rudix_"
_KEY_RANDOM_BYTES = 32
_PREFIX_DISPLAY_LENGTH = 16

# Token-only permission granted by the ``quality_gates:run`` scope. No human role
# carries it: people keep the owner/admin role check on the quality-gate routes.
QUALITY_GATES_RUN_PERMISSION = "quality_gates:run"

# Permission granted by the ``evaluations:run`` scope that lets a token start an evaluation
# run (``POST /evaluations/run``). People keep the owner/admin role check on that route.
EVALUATIONS_RUN_PERMISSION: str = PermissionType.evaluations_run.value

# Permission granted by the opt-in ``evaluations:manage`` scope: it lets CI (the evaluation
# bootstrap, ``ci/scripts/eval_bootstrap.py``) list, create and edit the organisation's
# evaluation sets and questions, publish a set, and list, read and create quality gates.
# People keep their role checks on those routes. Grant it only to CI credentials.
EVALUATIONS_MANAGE_PERMISSION: str = PermissionType.evaluations_manage.value

SCOPE_TO_PERMISSIONS: dict[str, frozenset[str]] = {
    "documents:read": frozenset({PermissionType.documents_view}),
    "documents:write": frozenset(
        {
            PermissionType.documents_view,
            PermissionType.documents_upload,
            PermissionType.documents_delete,
            PermissionType.documents_manage,
        }
    ),
    # 1.0.0 (R10-01): the public collection operations.
    "collections:read": frozenset({PermissionType.collections_view}),
    "collections:write": frozenset(
        {
            PermissionType.collections_view,
            PermissionType.collections_create,
            PermissionType.collections_manage,
            PermissionType.collections_delete,
        }
    ),
    "chat:write": frozenset(
        {
            PermissionType.chat_use,
            PermissionType.chat_use_collections,
            PermissionType.chat_manage_sessions,
        }
    ),
    "evaluations:run": frozenset(
        {
            PermissionType.evaluations_view,
            PermissionType.evaluations_create,
            PermissionType.evaluations_run,
        }
    ),
    # Lets CI keep its managed evaluation set and quality gate in step with the repository.
    # It does not cover deleting sets or gates, editing gates, or overriding gate runs.
    "evaluations:manage": frozenset({PermissionType.evaluations_manage}),
    # Lets CI find a completed evaluation run, trigger a gate run and read its report.
    # It does not cover creating, editing, deleting or overriding gates.
    "quality_gates:run": frozenset(
        {
            PermissionType.evaluations_view,
            QUALITY_GATES_RUN_PERMISSION,
        }
    ),
    "webhooks:manage": frozenset(
        {
            PermissionType.webhooks_list,
            PermissionType.webhooks_create,
            PermissionType.webhooks_delete,
        }
    ),
    "connectors:manage": frozenset(),
}


class ApiKeysService:
    @staticmethod
    def generate_raw_key() -> str:
        random_part = secrets.token_urlsafe(_KEY_RANDOM_BYTES)
        return f"{_KEY_PREFIX}{random_part}"

    @staticmethod
    def hash_key(raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode()).hexdigest()

    @staticmethod
    def key_prefix(raw_key: str) -> str:
        return raw_key[:_PREFIX_DISPLAY_LENGTH]

    @staticmethod
    def is_expired(api_key: ApiKey) -> bool:
        if api_key.expires_at is None:
            return False
        return datetime.now(tz=UTC) > api_key.expires_at.replace(tzinfo=UTC)

    @staticmethod
    def scopes_to_permissions(scopes: list[str]) -> frozenset[str]:
        perms: set[str] = set()
        for scope in scopes:
            perms.update(SCOPE_TO_PERMISSIONS.get(scope, frozenset()))
        return frozenset(perms)

    @staticmethod
    def to_api_key_response(key: ApiKey) -> ApiKeyResponse:
        return ApiKeyResponse(
            id=str(key.id),
            organization_id=str(key.organization_id),
            name=key.name,
            description=key.description,
            key_prefix=key.key_prefix,
            scopes=key.scopes if isinstance(key.scopes, list) else [],
            status=key.status,
            expires_at=key.expires_at,
            last_used_at=key.last_used_at,
            created_by_id=str(key.created_by_id) if key.created_by_id else None,
            created_at=key.created_at,
            updated_at=key.updated_at,
        )

    @classmethod
    def to_api_key_created_response(cls, key: ApiKey, raw_key: str) -> ApiKeyCreatedResponse:
        base = cls.to_api_key_response(key)
        return ApiKeyCreatedResponse(**base.model_dump(), raw_key=raw_key)
