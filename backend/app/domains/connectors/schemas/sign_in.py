"""What an admin types in to connect a source that has no OAuth sign-in.

A declaration only: it never holds a value, so it is shown in the catalog as it is.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import ConnectorAuthType

# These cannot be used without a secret, which only the encrypted credential may hold.
KEY_AUTH_TYPES = frozenset(
    {ConnectorAuthType.api_token, ConnectorAuthType.service_account, ConnectorAuthType.basic}
)
API_TOKEN_FIELD = "api_token"


class SignInField(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    title: str = Field(min_length=1, max_length=120)
    help: str | None = Field(default=None, max_length=500)
    # Shown as a password input; errors never name anything but the title.
    secret: bool = False
    # The whole value must match; written so that Python and JavaScript read it the same way.
    pattern: str | None = Field(default=None, max_length=500)
    max_length: int = Field(default=256, ge=1, le=16_384)

    @field_validator("pattern")
    @classmethod
    def validate_pattern(cls, value: str | None) -> str | None:
        try:
            re.compile(value or "")
        except re.error as exc:
            raise ValueError("pattern is no regular expression") from exc
        return value


class ProviderKeySignIn(BaseModel):
    """``api_token``: one field of that name. ``service_account``: any fields, stored together
    as ``service_account_json``."""

    fields: tuple[SignInField, ...] = Field(min_length=1, max_length=20)
    # Settings (of ``config_schema``) that limit what the key may read, so the first check of
    # the key needs them. They are optional and stay changeable later.
    settings: tuple[str, ...] = ()
    # What to do at the provider, in one or two sentences.
    instruction: str = Field(min_length=1, max_length=500)
    # Least-privilege policy of the provider, for the admin to copy.
    policy: str | None = Field(default=None, max_length=4000)
    # False for a source anyone can read, such as a public website: there is nothing to hide.
    needs_secret: bool = True

    @model_validator(mode="after")
    def validate_fields(self) -> ProviderKeySignIn:
        names = [field.name for field in self.fields]
        if len(set(names)) != len(names):
            raise ValueError("sign-in fields must have different names")
        if self.needs_secret != any(field.secret for field in self.fields):
            raise ValueError("a sign-in with a key needs a secret field, one without has none")
        return self


def check_sign_in(
    sign_in: ProviderKeySignIn, auth_type: ConnectorAuthType, settings: set[str]
) -> None:
    """ValueError when the declaration does not fit the rest of the registration."""
    if auth_type not in (ConnectorAuthType.api_token, ConnectorAuthType.service_account):
        raise ValueError("sign_in is for the auth types api_token and service_account")
    names = [field.name for field in sign_in.fields]
    if auth_type is ConnectorAuthType.api_token and names != [API_TOKEN_FIELD]:
        raise ValueError("an api_token provider has the one sign-in field api_token")
    if not set(sign_in.settings) <= settings:
        raise ValueError("sign_in.settings must be properties of config_schema")
