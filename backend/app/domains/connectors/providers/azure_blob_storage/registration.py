"""Azure Blob Storage provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.azure_blob_storage.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_CONTAINERS,
    MAX_MB,
    MAX_NAME,
    MIME_TYPES,
)
from app.domains.connectors.providers.azure_blob_storage.sas import MAX_SAS_URL, SAS_URL_PATTERN
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="azure_blob_storage",
    display_name="Azure Blob Storage",
    capabilities=ProviderCapabilities(
        # A SAS URL, stored encrypted as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
        capabilities=frozenset(
            {
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=1000,
        notes=(
            "Reads the documents of chosen containers with a read-only SAS URL. The SAS does not "
            "say which people may read a file, so its documents stay closed until an "
            "administrator opens the connection."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "containers": {
                "type": "array",
                "items": {"type": "string", "maxLength": 63},
                "maxItems": MAX_CONTAINERS,
                "title": "Containers",
                "description": "The containers to sync.",
            },
            "prefix": {
                "type": "string",
                "title": "Folder",
                "description": "Only sync this folder of the containers, for example "
                "handbook/2026. Leave blank to sync everything in them.",
                "maxLength": MAX_NAME,
                "default": "",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(MIME_TYPES)},
                "title": "File types",
                "description": "Which files to sync: pdf, docx, txt, md, csv, or json.",
                "default": list(DEFAULT_FILE_TYPES),
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Larger files are left out.",
                "default": DEFAULT_MAX_MB,
            },
        },
        "required": ["containers"],
        "additionalProperties": False,
    },
    source_field="containers",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="sas_url",
                title="SAS URL",
                help="Azure shows it once as Blob SAS URL. Never enter an account key.",
                secret=True,
                pattern=SAS_URL_PATTERN,
                max_length=MAX_SAS_URL,
            ),
        ),
        instruction="In the Azure portal, open the container and choose Generate SAS. Allow only "
        "Read and List, set an expiry date, and copy the Blob SAS URL. A new one is needed "
        "when it expires.",
    ),
    reports_access=True,
    app_console_url="https://portal.azure.com/#browse/Microsoft.Storage%2FStorageAccounts",
)
