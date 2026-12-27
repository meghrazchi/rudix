"""Amazon S3 provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.amazon_s3.config import (
    BUCKET_PATTERN,
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    KEY_ID_PATTERN,
    MAX_MB,
    MIME_TYPES,
    REGION_PATTERN,
    SECRET_PATTERN,
)
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

_POLICY = """{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::EXAMPLE-BUCKET"
    },
    {
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::EXAMPLE-BUCKET/*"
    }
  ]
}"""

REGISTRATION = ProviderRegistration(
    key="amazon_s3",
    display_name="Amazon S3",
    capabilities=ProviderCapabilities(
        # An access key with its bucket, stored encrypted as ``service_account_json``.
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
            "Reads the documents of one bucket with a read-only access key. S3 does not say which "
            "people may read a file, so its documents stay closed until an administrator opens "
            "the connection."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "prefix": {
                "type": "string",
                "title": "Folder",
                "description": "Only sync this folder, for example handbook/2026. "
                "Leave blank to sync the whole bucket.",
                "maxLength": 1024,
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
        "additionalProperties": False,
    },
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="access_key_id",
                title="Access key ID",
                help="Of an IAM user that can only read this bucket.",
                pattern=KEY_ID_PATTERN,
                max_length=128,
            ),
            SignInField(
                name="secret_access_key",
                title="Secret access key",
                help="AWS shows it once, when the key is created.",
                secret=True,
                pattern=SECRET_PATTERN,
                max_length=256,
            ),
            SignInField(
                name="region",
                title="Region",
                help="Where the bucket is, for example eu-central-1.",
                pattern=REGION_PATTERN,
                max_length=32,
            ),
            SignInField(
                name="bucket",
                title="Bucket",
                help="Only the name, without s3:// or a folder.",
                pattern=BUCKET_PATTERN,
                max_length=63,
            ),
        ),
        # A policy for one folder refuses to list anything else.
        settings=("prefix",),
        instruction="Create an IAM user without console access, give it the policy below with "
        "the name of your bucket, and create an access key for it.",
        policy=_POLICY,
    ),
    reports_access=True,
    app_console_url="https://console.aws.amazon.com/iam/home#/users",
)
