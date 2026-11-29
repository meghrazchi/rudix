"""Validators of the connector provider and credential schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domains.connectors.schemas.connectors import (
    NormalizedExternalItem,
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.domains.connectors.schemas.credentials import OAuthTokenResponse
from app.models.enums import (
    ConnectorAuthType,
    ExternalItemType,
    ExternalItemVisibility,
)


def _oauth(**overrides: Any) -> ProviderOAuthConfig:
    data: dict[str, Any] = {
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
    }
    data.update(overrides)
    return ProviderOAuthConfig.model_validate(data)


def test_oauth_scopes_are_normalised_deduplicated_and_allow_none() -> None:
    config = _oauth(
        required_scopes=" read ",
        optional_scopes=["write", "write", " ", "admin"],
        default_scopes=("read", "write"),
    )
    assert config.required_scopes == ("read",)
    assert config.optional_scopes == ("write", "admin")
    assert config.allowed_scopes == frozenset({"read", "write", "admin"})

    empty = _oauth(default_scopes=None, required_scopes=None, optional_scopes=None)
    assert empty.default_scopes == () and empty.allowed_scopes == frozenset()

    from_set = _oauth(optional_scopes={"a"}, default_scopes={"a"})
    assert from_set.optional_scopes == ("a",)


def test_oauth_scope_validation_errors() -> None:
    with pytest.raises(ValidationError, match="string or list"):
        _oauth(default_scopes=5)
    with pytest.raises(ValidationError, match="included in required or optional"):
        _oauth(default_scopes=["x"], required_scopes=[], optional_scopes=["y"])
    with pytest.raises(ValidationError, match="include every required scope"):
        _oauth(default_scopes=[], required_scopes=["r"])


def test_oauth_authorization_params_are_trimmed_and_must_be_non_blank() -> None:
    config = _oauth(additional_authorization_params={" prompt ": " consent "})
    assert config.additional_authorization_params == {"prompt": "consent"}
    with pytest.raises(ValidationError, match="blank keys or values"):
        _oauth(additional_authorization_params={"prompt": "  "})
    with pytest.raises(ValidationError, match="blank keys or values"):
        _oauth(additional_authorization_params={" ": "x"})


def _registration(**overrides: Any) -> ProviderRegistration:
    data: dict[str, Any] = {
        "key": " My-Provider_1 ",
        "display_name": " Provider ",
        "capabilities": ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
    }
    data.update(overrides)
    return ProviderRegistration.model_validate(data)


def test_provider_registration_validators() -> None:
    registration = _registration(config_schema={"type": "object"})
    assert registration.key == "my-provider_1"
    assert registration.display_name == "Provider"

    with pytest.raises(ValidationError, match="lowercase letters, digits"):
        _registration(key="bad key!")
    with pytest.raises(ValidationError, match="key must not be blank"):
        _registration(key="   ")
    with pytest.raises(ValidationError, match="display_name must not be blank"):
        _registration(display_name=" ")
    with pytest.raises(ValidationError, match="must describe a JSON object"):
        _registration(config_schema={"type": "array"})
    assert _registration(config_schema={}).config_schema == {}


def _item(**overrides: Any) -> NormalizedExternalItem:
    data: dict[str, Any] = {
        "organization_id": uuid4(),
        "provider_key": " Jira ",
        "provider_item_id": " ITEM-1 ",
        "item_type": ExternalItemType.issue,
        "title": " Title ",
        "source_url": " https://example.com/i/1 ",
        "content_hash": "A" * 64,
        "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        "sync_version": 1,
    }
    data.update(overrides)
    return NormalizedExternalItem.model_validate(data)


def test_normalized_item_normalises_fields() -> None:
    item = _item(provider_parent_id="  ", mime_type=" text/plain ", acl_hash=None)
    assert item.provider_key == "jira"
    assert item.provider_item_id == "ITEM-1" and item.title == "Title"
    assert item.source_url == "https://example.com/i/1"
    assert item.content_hash == "a" * 64
    assert item.provider_parent_id is None
    assert item.mime_type == "text/plain" and item.acl_hash is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_url": "ftp://example.com/x"}, "HTTP\\(S\\) URL"),
        ({"source_url": " "}, "source_url must not be blank"),
        ({"content_hash": "g" * 64}, "lowercase SHA-256 hex digest"),
        ({"title": "   "}, "required field must not be blank"),
        ({"item_type": ExternalItemType.comment}, "require provider_parent_id"),
        ({"item_type": ExternalItemType.attachment, "provider_parent_id": " "}, "parent_id"),
        ({"visibility": ExternalItemVisibility.collection}, "requires collection_id"),
    ],
)
def test_normalized_item_rejections(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _item(**overrides)


def test_normalized_item_accepts_related_items() -> None:
    comment = _item(item_type=ExternalItemType.comment, provider_parent_id="ITEM-1")
    assert comment.provider_parent_id == "ITEM-1"
    scoped = _item(visibility=ExternalItemVisibility.collection, collection_id=uuid4())
    assert scoped.visibility == ExternalItemVisibility.collection
    assert _item(source_url="http://example.com/plain").source_url == "http://example.com/plain"


def test_oauth_token_response_resolves_scopes_in_priority_order() -> None:
    explicit = OAuthTokenResponse(access_token="t", scopes=[" a ", "a", "", "b"], scope="ignored")
    assert explicit.resolved_scopes(["fallback"]) == ["a", "b"]

    from_scope = OAuthTokenResponse(access_token="t", scope="x  y x")
    assert from_scope.resolved_scopes(["fallback"]) == ["x", "y"]

    fallback = OAuthTokenResponse(access_token="t")
    assert fallback.resolved_scopes([" f ", "f", "g"]) == ["f", "g"]
