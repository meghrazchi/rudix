"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.github.adapter import GitHubAdapter

PROVIDER_KEY = "github"
ADAPTER = GitHubAdapter()
