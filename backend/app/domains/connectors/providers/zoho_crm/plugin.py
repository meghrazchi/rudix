"""Entry point for ``provider_discovery``."""

from app.domains.connectors.providers.zoho_crm.adapter import ZohoCrmConnectorAdapter
from app.domains.connectors.providers.zoho_crm.registration import REGISTRATION

PROVIDER_KEY = REGISTRATION.key
ADAPTER = ZohoCrmConnectorAdapter()
