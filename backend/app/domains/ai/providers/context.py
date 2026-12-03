"""Provider resolution context (1.1.0, R11-07; cross-release contract ``ProviderContext``).

``ProviderContext`` names the organization a model call is made for. The factory's
``get_chat_provider_for(ctx, key)`` and ``get_embedding_provider_for(ctx, key)`` bind a
provider to it; ``get_chat_provider(key)`` without a context resolves the organization from
the tenant context of the call instead.

``PreparedCall`` is what a routed provider resolved for one call: the provider that will
answer, the request after the organization's model policy, the circuit-breaker scope, and
the hook that reports an error back (an auth failure marks an organization key invalid).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.core.logging import get_logger

logger = get_logger("ai.providers.context")


class CredentialSource(StrEnum):
    organization = "organization"
    platform = "platform"


@dataclass(frozen=True)
class ProviderContext:
    organization_id: UUID
    task_type: str | None = None
    request_id: str | None = None


ErrorHook = Callable[[BaseException], Awaitable[None]]


@dataclass(frozen=True)
class PreparedCall:
    target: Any
    request: Any
    credential_source: CredentialSource = CredentialSource.platform
    # Set for organization keys: the breaker is per (organization, provider, model).
    breaker_scope: str | None = None
    on_error: ErrorHook | None = None
    # R11-10: the organization the call is traced against (None: the tenant context).
    organization_id: UUID | None = None

    async def notify_error(self, exc: BaseException) -> None:
        """Report ``exc`` to the hook; never raises (the caller re-raises ``exc``)."""
        if self.on_error is None or not isinstance(exc, Exception):
            return
        try:
            await self.on_error(exc)
        except Exception as hook_exc:
            logger.warning("provider.error_hook.failed", error_type=type(hook_exc).__name__)
