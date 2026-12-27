"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.jira.adapter import JiraConnectorAdapter
from app.domains.connectors.providers.jira.registration import REGISTRATION

PROVIDER_KEY = REGISTRATION.key
ADAPTER = JiraConnectorAdapter()
