"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.bitbucket.adapter import BitbucketAdapter

PROVIDER_KEY = "bitbucket"
ADAPTER = BitbucketAdapter()
