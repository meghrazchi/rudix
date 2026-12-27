"""Registers the Salesforce adapter with the sync engine."""

from app.domains.connectors.providers.salesforce.adapter import SalesforceConnectorAdapter

PROVIDER_KEY = "salesforce"
ADAPTER = SalesforceConnectorAdapter()
