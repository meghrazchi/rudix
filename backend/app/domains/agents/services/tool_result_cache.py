"""Cross-run cache of read-only agent tool results (1.3.0, R13-06).

A tool whose spec sets ``cacheable_output`` (``search_documents``, ``get_document_outline``)
returns the same result for the same arguments while the principal's access and the
documents have not changed, so the executor stores the redacted output and serves it again
to later runs. The cache sits inside ``AgentToolExecutor``, after the role, organization,
policy-override, and budget checks, so a hit still writes the call record, the audit event,
and the usage event, and still passes the output budget; only the handler is skipped.

The key (a SHA-256, no argument or document text in it) is built under the organization
scope of ``app.core.cache``, so it carries the organization id and its cache version, plus:

- the tool name and its normalized arguments (``None`` dropped, strings stripped, keys
  sorted);
- the principal's permission fingerprint (R12-08, ``compute_permission_fingerprint``), taken
  with the checks these tools make (``Action.list`` and ``Action.view``, documents of every
  status but deleted): the documents the principal may list and view and their change
  markers (status included). It is computed on every call (one org-wide document query and
  two policy-engine batch filters, more than a miss saves), so a grant, deny, role-permission
  change, new or changed document gives another key at once;
- the principal's user id, roles, and API key permissions (listing visibility is per user);
- the index generation: ``DOCUMENT_INDEX_VERSION`` and the active index versions.

Never cached: side-effect tools (``ToolSpec`` refuses ``cacheable_output`` on them and the
lookup checks again), runs without a database session, a scope with more documents than
``CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS`` (no fingerprint), and results of failed calls.
The entry lives ``AGENT_TOOL_CACHE_TTL_SECONDS`` (short, as a bound on any staleness).
Every failure is a miss. Organizations above the scope cap pay one bounded document query per
call and never hit; they should set ``AGENT_TOOL_CACHE_ENABLED=false``. The metric is
``rudix_chat_result_cache_total{cache="agent_tool"}``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.cache import OrgScope, cache_available
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.logging import log_agent_event
from app.core.metrics import record_chat_result_cache
from app.domains.agents.schemas import ToolCall, ToolEffectPolicy, ToolSpec

NAMESPACE_AGENT_TOOL: Final = "agent_tool"
CACHE_KEY_SCHEMA_VERSION: Final = 1
_METRIC: Final = "agent_tool"
_ADAPTER: Final = TypeAdapter(dict[str, Any])


def normalize_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """Arguments with ``None`` dropped and strings stripped, recursively (key order is
    fixed when the key is serialized)."""
    return {key: _normalize_value(value) for key, value in arguments.items() if value is not None}


def _normalize_value(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return normalize_arguments(value)
    if isinstance(value, list):
        return [_normalize_value(item) for item in value if item is not None]
    return value


def call_identity(tool_name: str, arguments: dict[str, Any]) -> str:
    """A call's identity: the tool and its normalized arguments, keys sorted."""
    return json.dumps(
        [tool_name, normalize_arguments(arguments)],
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def _sha256(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def index_generation() -> str:
    return json.dumps(
        [settings.document_index_version, list(settings.active_index_versions)],
        separators=(",", ":"),
    )


def cache_key(
    *,
    call: ToolCall,
    principal: AuthenticatedPrincipal,
    fingerprint: str,
) -> str:
    access = [
        principal.user_id,
        sorted(principal.roles or []),
        sorted(principal.api_key_permissions) if principal.api_key_permissions else None,
    ]
    material = json.dumps(
        [
            CACHE_KEY_SCHEMA_VERSION,
            call_identity(call.tool_name, call.arguments),
            fingerprint,
            index_generation(),
            access,
        ],
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return _sha256(f"agent_tool|{material}")


@dataclass
class ToolCacheSlot:
    """The cache state of one call: a ``hit`` output, or where to ``store`` a fresh one."""

    hit: dict[str, Any] | None = None
    version: int | None = None
    key: str | None = None
    organization_id: UUID | None = None
    tool_name: str = ""

    async def store(self, output: dict[str, Any]) -> None:
        """Store a redacted output of this call; a no-op without a slot; never raises."""
        if self.key is None or self.version is None or self.organization_id is None:
            return
        try:
            await write_many(
                scope=OrgScope(self.organization_id),
                version=self.version,
                namespace=NAMESPACE_AGENT_TOOL,
                values={self.key: output},
                ttl=settings.agent_tool_cache_ttl_seconds,
                adapter=_ADAPTER,
            )
        except Exception as exc:
            _failed(self.tool_name, exc)
            return
        record_chat_result_cache(_METRIC, "stored")


def _failed(tool_name: str, exc: Exception) -> None:
    record_chat_result_cache(_METRIC, "error")
    log_agent_event(
        event="agent.tool_cache.failed",
        tool_name=tool_name,
        error=exc.__class__.__name__,
    )


def cacheable(spec: ToolSpec) -> bool:
    return (
        settings.agent_tool_cache_enabled
        and spec.cacheable_output
        and spec.effect_policy is ToolEffectPolicy.read_only
    )


async def open_slot(
    *,
    session: AsyncSession | None,
    spec: ToolSpec,
    call: ToolCall,
    principal: AuthenticatedPrincipal,
) -> ToolCacheSlot:
    """Look the call up; ``hit`` holds the cached redacted output on a hit. Never raises."""
    if session is None or not cacheable(spec) or not cache_available():
        return ToolCacheSlot()
    try:
        return await _lookup(session, call=call, principal=principal)
    except Exception as exc:
        _failed(call.tool_name, exc)
        return ToolCacheSlot()


async def _lookup(
    session: AsyncSession, *, call: ToolCall, principal: AuthenticatedPrincipal
) -> ToolCacheSlot:
    # Imported here: the application layer imports the agent services.
    from app.application.chat.permission_fingerprint import (
        LISTING_ACTIONS,
        NOT_DELETED,
        compute_permission_fingerprint,
    )

    # Both identifiers were checked against the principal before the lookup.
    organization_id = UUID(str(principal.organization_id))
    fingerprint = await compute_permission_fingerprint(
        session,
        principal=principal,
        organization_id=organization_id,
        user_id=UUID(principal.user_id),
        user_roles=list(principal.roles or []),
        document_ids=None,
        max_documents=settings.chat_answer_cache_max_scope_documents,
        # The tools list and open documents of any status, so the key follows those checks.
        actions=LISTING_ACTIONS,
        statuses=NOT_DELETED,
    )
    if fingerprint is None:
        record_chat_result_cache(_METRIC, "skipped")
        return ToolCacheSlot()
    key = cache_key(call=call, principal=principal, fingerprint=fingerprint)
    version, hits = await read_many(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_AGENT_TOOL,
        key_ids=[key],
        adapter=_ADAPTER,
    )
    if version is None:
        return ToolCacheSlot()
    slot = ToolCacheSlot(
        version=version, key=key, organization_id=organization_id, tool_name=call.tool_name
    )
    cached = hits.get(key)
    if cached is None:
        record_chat_result_cache(_METRIC, "miss")
        return slot
    record_chat_result_cache(_METRIC, "hit")
    slot.hit = cached
    return slot
