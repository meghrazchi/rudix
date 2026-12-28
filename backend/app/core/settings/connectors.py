"""Connector framework settings."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    field_validator,
)
from pydantic_settings import NoDecode

from app.core.settings.enums import (
    ConnectorOAuthClientSettings,
    ConnectorRolloutStage,
)

if TYPE_CHECKING:
    from app.core.config import Settings


class ConnectorsSettings(BaseModel):
    connector_sync_schedule_poll_interval_seconds: int = Field(default=60, ge=10, le=3600)
    connector_credential_encryption_key: SecretStr | None = None
    connector_credential_encryption_key_id: str = Field(
        default="default",
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z0-9._:-]+$",
    )
    connector_oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    connector_oauth_clients: Annotated[list[ConnectorOAuthClientSettings], NoDecode] = Field(
        default_factory=list
    )
    feature_enable_connectors: bool = True
    connector_rollout_stage: ConnectorRolloutStage = ConnectorRolloutStage.all

    # A sync never stalls: every wait below has an end, and what ends it is shown to people.
    # Longest single provider call (a page, a file, a batch of groups, a token refresh).
    connector_sync_call_timeout_seconds: int = Field(default=300, ge=5, le=3600)
    # A run that commits nothing for this long is stopped and tried again.
    connector_sync_stall_seconds: int = Field(default=900, ge=60, le=86_400)
    # One task works this long, then hands the run to a new task at the next page. Lowered
    # automatically when the task's soft time limit is too close.
    connector_sync_run_budget_seconds: int = Field(default=700, ge=60, le=86_400)
    # Downloads inside one page; the rest of the page's files follow at the end of the run.
    connector_sync_page_download_seconds: int = Field(default=120, ge=1, le=3600)
    # Pages in a row that bring no item this run has not seen yet.
    connector_sync_max_idle_pages: int = Field(default=1000, ge=10, le=1_000_000)
    # Interruptions (lost worker, time limit) in a row without a committed page.
    connector_sync_max_resumes: int = Field(default=5, ge=1, le=100)
    # Tries after temporary errors without progress; the pause doubles from base to max.
    connector_sync_max_retries: int = Field(default=6, ge=1, le=100)
    connector_sync_retry_base_seconds: int = Field(default=60, ge=1, le=3600)
    connector_sync_retry_max_seconds: int = Field(default=1800, ge=1, le=86_400)
    # Longest wait for one rate limit, whatever the provider asks, and how many in a row.
    connector_sync_max_wait_seconds: int = Field(default=3600, ge=60, le=86_400)
    connector_sync_max_deferrals: int = Field(default=24, ge=1, le=1000)
    # A queued run no worker took is sent again after this time, then after twice as long.
    connector_sync_queued_resend_seconds: int = Field(default=900, ge=60, le=86_400)
    # Items a run may leave out (at least this many, or a tenth of what it saw).
    connector_sync_max_skipped_items: int = Field(default=200, ge=0, le=1_000_000)
    # A full pass that would remove this share of the source waits for a second full pass.
    # 0 percent turns the check off.
    connector_sync_delete_guard_min_items: int = Field(default=20, ge=1, le=1_000_000)
    connector_sync_delete_guard_percent: int = Field(default=50, ge=0, le=100)
    connector_sync_delete_confirm_seconds: int = Field(default=300, ge=0, le=86_400)
    # Items a full pass reads by id before it removes them, for sources whose listing may leave
    # out what still exists (Notion). The others wait for the next full pass.
    connector_sync_missing_checks_per_run: int = Field(default=200, ge=1, le=10_000)
    # Members of a group the source no longer lets us read count this long after the last read.
    connector_group_members_max_age_seconds: int = Field(default=604_800, ge=3600, le=7_776_000)
    # Stored items whose readers a sync asks for again, longest unchecked first, for sources
    # that do not report every changed permission (SharePoint). 0 turns it off.
    connector_access_checks_per_run: int = Field(default=200, ge=0, le=5000)
    # Admins are told this many days before a key they typed in ends.
    connector_key_expiry_notice_days: int = Field(default=3, ge=1, le=90)
    # Each step of "Check connection".
    connector_check_timeout_seconds: int = Field(default=20, ge=1, le=60)

    @field_validator("connector_oauth_clients", mode="before")
    @classmethod
    def validate_connector_oauth_clients(
        cls, value: object
    ) -> list[ConnectorOAuthClientSettings] | list[dict[str, Any]]:
        if value is None:
            return []
        raw_items: list[object]
        if isinstance(value, str):
            normalized_text = value.strip()
            if not normalized_text:
                return []
            try:
                parsed = json.loads(normalized_text)
            except json.JSONDecodeError as exc:
                raise ValueError("connector_oauth_clients must be valid JSON") from exc
            if not isinstance(parsed, list):
                raise ValueError("connector_oauth_clients JSON value must be an array")
            raw_items = list(parsed)
        elif isinstance(value, list):
            raw_items = list(value)
        else:
            raise ValueError("connector_oauth_clients must be a JSON array or list")

        normalized_items: list[ConnectorOAuthClientSettings] = []
        seen_providers: set[str] = set()
        for item in raw_items:
            client_config = ConnectorOAuthClientSettings.model_validate(item)
            if client_config.provider_key in seen_providers:
                raise ValueError(
                    f"duplicate connector OAuth provider_key: {client_config.provider_key}"
                )
            seen_providers.add(client_config.provider_key)
            normalized_items.append(client_config)
        return normalized_items


def validate_connector_rollout(settings: Settings) -> None:
    if settings.connector_rollout_stage == ConnectorRolloutStage.off:
        settings.feature_enable_connectors = False
