"""Langfuse clients for organizations' own projects (1.1.0, R11-10, decision D3).

With ``LANGFUSE_ORG_PROJECTS_ENABLED`` on, an owner may store their own Langfuse host and keys
(``/model-credentials/observability``). Traces of that organization then also go to its own
project; the platform project keeps receiving them, tagged with the organization.

The pool is per process: ``warm(org)`` (async, called by the provider layer before a model
call) loads the organization's settings at most once per
``LANGFUSE_ORG_SETTINGS_CACHE_SECONDS`` and builds one client; ``get(org)`` (sync, called when
a trace is sent) returns it. At most ``LANGFUSE_ORG_CLIENT_POOL_SIZE`` clients are kept (least
recently used dropped first). A change through the API drops this process's entry at once;
other processes pick it up when their entry expires.

A client that is dropped, replaced or evicted is shut down (``Langfuse.shutdown``: flush, stop
its consumer threads, unregister its exit hook) in a short daemon thread, so the caller does
not wait for the flush and old clients do not leak threads. ``flush_all`` (process shutdown)
shuts every client down in the calling thread.

The platform settings are the floor: the effective redaction is the stricter of the platform's
and the organization's mode, the sample rate the lower of both, and input/output capture is on
only when both allow it. An organization can redact more, never less.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from app.core.settings.enums import LangfuseRedactionMode

_logger = logging.getLogger("observability.langfuse_org")

_REDACTION_ORDER = {
    LangfuseRedactionMode.none: 0,
    LangfuseRedactionMode.inputs: 1,
    LangfuseRedactionMode.all: 2,
}


@dataclass(frozen=True)
class OrgLangfuseConfig:
    """An organization's Langfuse project, decrypted; ``version`` changes on every update."""

    host: str
    public_key: str
    secret_key: SecretStr
    redaction_mode: LangfuseRedactionMode
    sample_rate: float
    capture_input_output: bool
    version: str


@dataclass(frozen=True)
class OrgTraceTarget:
    client: Any
    redaction_mode: LangfuseRedactionMode
    sample_rate: float
    capture_input_output: bool


@dataclass
class _Entry:
    target: OrgTraceTarget | None
    version: str | None
    loaded_at: float


OrgLangfuseLoader = Callable[[UUID], Awaitable[OrgLangfuseConfig | None]]
ClientFactory = Callable[[OrgLangfuseConfig], Any]
ClientRetirer = Callable[[Any], None]


def stricter_redaction(
    platform: LangfuseRedactionMode, organization: LangfuseRedactionMode
) -> LangfuseRedactionMode:
    if _REDACTION_ORDER[organization] > _REDACTION_ORDER[platform]:
        return organization
    return platform


def effective_settings(config: OrgLangfuseConfig) -> tuple[LangfuseRedactionMode, float, bool]:
    """``(redaction_mode, sample_rate, capture_input_output)`` with the platform as floor."""
    from app.core.config import settings

    return (
        stricter_redaction(settings.langfuse_redaction_mode, config.redaction_mode),
        min(settings.langfuse_sample_rate, config.sample_rate),
        settings.langfuse_capture_input_output and config.capture_input_output,
    )


def _default_client_factory(config: OrgLangfuseConfig) -> Any:
    from langfuse import Langfuse  # type: ignore[import-untyped]

    return Langfuse(
        public_key=config.public_key,
        secret_key=config.secret_key.get_secret_value(),
        host=config.host,
    )


async def _default_loader(organization_id: UUID) -> OrgLangfuseConfig | None:
    from app.domains.model_provider.services.observability_settings import (
        load_org_langfuse_config,
    )

    return await load_org_langfuse_config(organization_id)


def _shutdown(client: Any) -> None:
    try:
        client.shutdown()
    except Exception as exc:
        _logger.debug("langfuse_org.shutdown_failed error=%s", exc.__class__.__name__)


def _shutdown_in_background(client: Any) -> None:
    """Shut a client down off the hot path (``shutdown`` blocks while it flushes)."""
    threading.Thread(
        target=_shutdown, args=(client,), name="langfuse-org-shutdown", daemon=True
    ).start()


def _key(organization_id: UUID | str) -> str | None:
    try:
        return str(UUID(str(organization_id)))
    except ValueError:
        return None


class OrgLangfusePool:
    def __init__(
        self,
        *,
        loader: OrgLangfuseLoader | None = None,
        client_factory: ClientFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
        retire: ClientRetirer | None = None,
    ) -> None:
        self.loader = loader or _default_loader
        self.client_factory = client_factory or _default_client_factory
        self._retire = retire or _shutdown_in_background
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    @staticmethod
    def _enabled() -> bool:
        from app.core.config import settings

        return settings.langfuse_org_projects_enabled

    async def warm(self, organization_id: UUID | str | None) -> None:
        """Load the organization's project when its entry is missing or expired; never
        raises (a failed load keeps the previous client until the next expiry)."""
        if organization_id is None or not self._enabled():
            return
        key = _key(organization_id)
        if key is None:
            return
        from app.core.config import settings

        now = self._clock()
        entry = self._entries.get(key)
        if (
            entry is not None
            and now - entry.loaded_at < settings.langfuse_org_settings_cache_seconds
        ):
            self._entries.move_to_end(key)
            return
        try:
            config = await self.loader(UUID(key))
        except Exception as exc:
            _logger.warning(
                "langfuse_org.load_failed organization_id=%s error=%s",
                key,
                exc.__class__.__name__,
            )
            if entry is not None:
                entry.loaded_at = now
            else:
                self._put(key, _Entry(target=None, version=None, loaded_at=now))
            return
        self._put(key, self._entry(config, entry, now))

    def _entry(self, config: OrgLangfuseConfig | None, old: _Entry | None, now: float) -> _Entry:
        if config is None:
            return _Entry(target=None, version=None, loaded_at=now)
        client = None
        if old is not None and old.target is not None and old.version == config.version:
            client = old.target.client
        else:
            try:
                client = self.client_factory(config)
            except Exception as exc:
                _logger.warning("langfuse_org.client_failed error=%s", exc.__class__.__name__)
                return _Entry(target=None, version=None, loaded_at=now)
        redaction, sample_rate, capture = effective_settings(config)
        target = OrgTraceTarget(
            client=client,
            redaction_mode=redaction,
            sample_rate=sample_rate,
            capture_input_output=capture,
        )
        return _Entry(target=target, version=config.version, loaded_at=now)

    def _put(self, key: str, entry: _Entry) -> None:
        from app.core.config import settings

        old = self._entries.pop(key, None)
        if old is not None and old.target is not None:
            if entry.target is None or entry.target.client is not old.target.client:
                self._retire(old.target.client)
        self._entries[key] = entry
        while len(self._entries) > settings.langfuse_org_client_pool_size:
            _, evicted = self._entries.popitem(last=False)
            if evicted.target is not None:
                self._retire(evicted.target.client)

    def get(self, organization_id: UUID | str | None) -> OrgTraceTarget | None:
        """The organization's trace target, when one is loaded (no I/O)."""
        if organization_id is None or not self._enabled():
            return None
        key = _key(organization_id)
        entry = self._entries.get(key) if key is not None else None
        return entry.target if entry is not None else None

    def drop(self, organization_id: UUID | str) -> None:
        """Forget this process's entry (the settings changed); shuts its client down."""
        key = _key(organization_id)
        entry = self._entries.pop(key, None) if key is not None else None
        if entry is not None and entry.target is not None:
            self._retire(entry.target.client)

    def flush_all(self) -> None:
        """Process shutdown: send what is queued and stop every client (in this thread)."""
        entries = list(self._entries.values())
        self._entries.clear()
        for entry in entries:
            if entry.target is not None:
                _shutdown(entry.target.client)

    def reset(self) -> None:
        self._entries.clear()


org_langfuse_pool = OrgLangfusePool()
