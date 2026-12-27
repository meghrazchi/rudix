"""Hooks the Microsoft Teams adapter into the sync adapter registry."""

from __future__ import annotations

from app.domains.connectors.providers.microsoft_teams.adapter import MicrosoftTeamsAdapter
from app.domains.connectors.providers.microsoft_teams.registration import (
    PROVIDER_KEY as PROVIDER_KEY,
)

ADAPTER = MicrosoftTeamsAdapter()
