"""Registers the ServiceNow adapter (see ``provider_discovery``)."""

from app.domains.connectors.providers.servicenow.adapter import ServiceNowConnectorAdapter

PROVIDER_KEY = "servicenow"
ADAPTER = ServiceNowConnectorAdapter()
