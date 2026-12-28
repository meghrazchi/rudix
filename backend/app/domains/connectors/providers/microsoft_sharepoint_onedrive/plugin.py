"""Registers the adapter; found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.registration import (
    PROVIDER_KEY as PROVIDER_KEY,
)

ADAPTER = MicrosoftSharePointOneDriveConnectorAdapter()
