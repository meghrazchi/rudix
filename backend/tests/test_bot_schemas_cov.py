from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.bots.schemas import bots as mod
from app.domains.bots.schemas.bots import (
    BotCredentialUpdateRequest,
    BotInstallationCreateRequest,
    BotInstallationUpdateRequest,
    BotSlackOAuthStartRequest,
    BotUserMappingUpsertRequest,
)


def test_secret_like_config_keys_walks_nested_dicts_and_lists() -> None:
    config = {
        "ok": {"fine": 1},
        "Api_Token": "x",
        "nested": {"clientSecret": "y", "list": [{"password": "z"}, {"safe": 1}]},
        "creds": [{"Authorization": "Bearer"}],
        "credential_id": 1,
    }
    assert mod._secret_like_config_keys(config) == sorted(
        [
            "Api_Token",
            "nested.clientSecret",
            "nested.list[0].password",
            "creds[0].Authorization",
            "credential_id",
        ]
    )
    assert mod._secret_like_config_keys({"plain": [1, 2]}) == []
    assert mod._secret_like_config_keys("scalar") == []


def test_ensure_safe_config_and_strip_required() -> None:
    assert mod._ensure_safe_config(None) is None
    assert mod._ensure_safe_config({"a": 1}) == {"a": 1}
    with pytest.raises(ValueError, match="must not contain secrets"):
        mod._ensure_safe_config({"bot_token": "x"})
    assert mod._strip_required("  v ") == "v"
    with pytest.raises(ValueError, match="blank"):
        mod._strip_required("   ")


def test_installation_create_normalises_and_rejects_secrets() -> None:
    req = BotInstallationCreateRequest(
        provider="slack",
        external_workspace_id="  T1 ",
        external_tenant_id="   ",
        external_team_id=" team ",
        display_name=None,
        config={"theme": "dark"},
    )
    assert req.external_workspace_id == "T1" and req.external_tenant_id is None
    assert req.external_team_id == "team" and req.display_name is None
    assert req.status == "enabled" and req.config == {"theme": "dark"}

    for kwargs in (
        {"external_workspace_id": "   "},
        {"provider": "discord"},
        {"status": "paused"},
        {"config": {"slack": {"signing_secret": "x"}}},
    ):
        base = {"provider": "slack", "external_workspace_id": "T"}
        with pytest.raises(ValidationError):
            BotInstallationCreateRequest(**{**base, **kwargs})


def test_installation_update_validators() -> None:
    assert BotInstallationUpdateRequest(display_name="  ").display_name is None
    assert BotInstallationUpdateRequest(display_name=" Name ").display_name == "Name"
    assert BotInstallationUpdateRequest().config is None
    assert BotInstallationUpdateRequest(config={"a": 1}).config == {"a": 1}
    with pytest.raises(ValidationError):
        BotInstallationUpdateRequest(config={"password": "x"})


def test_user_mapping_validators() -> None:
    req = BotUserMappingUpsertRequest(
        external_user_id=" U1 ", rudix_user_id=" abc ", external_email="  A@B.Com "
    )
    assert (req.external_user_id, req.rudix_user_id, req.external_email) == ("U1", "abc", "a@b.com")
    assert (
        BotUserMappingUpsertRequest(
            external_user_id="U", rudix_user_id="r", external_email="  "
        ).external_email
        is None
    )
    assert (
        BotUserMappingUpsertRequest(
            external_user_id="U", rudix_user_id="r", external_email=None
        ).external_email
        is None
    )
    with pytest.raises(ValidationError):
        BotUserMappingUpsertRequest(external_user_id="  ", rudix_user_id="r")


def test_credential_request_hides_token_and_dedupes_scopes() -> None:
    req = BotCredentialUpdateRequest(bot_token="xoxb-1", scopes=[" a ", "a", "", "b"])
    assert req.scopes == ["a", "b"]
    assert "xoxb-1" not in repr(req) and "xoxb-1" not in req.model_dump_json()
    with pytest.raises(ValidationError, match="must not be blank"):
        BotCredentialUpdateRequest(bot_token="   ")


def test_slack_oauth_start_request_normalisation() -> None:
    req = BotSlackOAuthStartRequest(scopes=[" x ", "x", " "], redirect_uri=" https://a.test/cb ")
    assert req.scopes == ["x"] and req.redirect_uri == "https://a.test/cb"
    empty = BotSlackOAuthStartRequest(scopes=None, redirect_uri="  ")
    assert empty.scopes is None and empty.redirect_uri is None
    assert BotSlackOAuthStartRequest().redirect_uri is None
