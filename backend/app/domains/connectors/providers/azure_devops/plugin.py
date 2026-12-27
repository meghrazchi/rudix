"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.azure_devops.adapter import AzureDevOpsAdapter

PROVIDER_KEY = "azure_devops"
ADAPTER = AzureDevOpsAdapter()
