"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.gitlab.adapter import GitLabAdapter

PROVIDER_KEY = "gitlab"
ADAPTER = GitLabAdapter()
