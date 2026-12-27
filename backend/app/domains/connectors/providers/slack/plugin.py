"""Registers the Slack adapter with the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.slack.adapter import SlackConnectorAdapter
from app.domains.connectors.providers.slack.registration import REGISTRATION

PROVIDER_KEY = REGISTRATION.key
ADAPTER = SlackConnectorAdapter()
