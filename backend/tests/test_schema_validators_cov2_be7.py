"""Pydantic validators and small pure helpers: blank handling, trimming, normalisation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.domains.ab_testing.schemas.ab_testing import (
    CreateAbExperimentRequest,
    CreateAbVariantRequest,
    UpdateAbExperimentRequest,
)
from app.domains.bots.schemas.bots import BotInstallationUpdateRequest, BotSlackOAuthStartRequest
from app.domains.quality_gates.services.quality_gate_service import _metric_float
from app.domains.rag_profiles.schemas.rag_profiles import (
    CreateRagProfileRequest,
    RagProfileConfig,
    SetCollectionOverrideRequest,
    UpdateRagProfileRequest,
)
from app.domains.sso.schemas.sso import UpsertSSOConfigRequest
from app.domains.team.services.invitation_service import can_resend
from app.domains.team.services.team_service import TeamService


def _fails(model: Any, field: str, **kwargs: Any) -> str:
    with pytest.raises(ValidationError) as info:
        model(**kwargs)
    assert any(field in str(err["loc"]) for err in info.value.errors())
    return str(info.value)


# ── rag profiles ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("field", ["rerank_model", "model_provider", "model_name"])
def test_rag_config_rejects_blank_strings_and_trims(field: str) -> None:
    _fails(RagProfileConfig, field, **{field: "   "})
    assert getattr(RagProfileConfig(**{field: "  value "}), field) == "value"
    assert getattr(RagProfileConfig(**{field: None}), field) is None


def test_rag_config_lowercases_rerank_provider() -> None:
    _fails(RagProfileConfig, "rerank_provider", rerank_provider=" ")
    assert RagProfileConfig(rerank_provider=" Cohere ").rerank_provider == "cohere"
    assert RagProfileConfig(rerank_provider=None).rerank_provider is None
    # The fallback behaviour is a literal; its validator only sees already-valid values.
    assert RagProfileConfig(rerank_fallback_behavior="original").rerank_fallback_behavior == (
        "original"
    )


def test_create_profile_request_trims_name_and_description() -> None:
    req = CreateRagProfileRequest(name="  Default ", description=" desc ")
    assert (req.name, req.description) == ("Default", "desc")
    assert CreateRagProfileRequest(name="x", description=None).description is None
    _fails(CreateRagProfileRequest, "name", name="   ")
    _fails(CreateRagProfileRequest, "description", name="x", description="  ")


def test_update_profile_request_name_validation() -> None:
    assert UpdateRagProfileRequest(name=None).name is None
    assert UpdateRagProfileRequest(name=" New ").name == "New"
    _fails(UpdateRagProfileRequest, "name", name="  ")


def test_collection_override_request_trims_profile_id() -> None:
    assert SetCollectionOverrideRequest(rag_profile_id=" abc ").rag_profile_id == "abc"
    _fails(SetCollectionOverrideRequest, "rag_profile_id", rag_profile_id=" ")


# ── ab testing ────────────────────────────────────────────────────────────────


def test_ab_experiment_validators() -> None:
    req = CreateAbExperimentRequest(name=" Exp ", evaluation_set_id=" set-1 ")
    assert (req.name, req.evaluation_set_id) == ("Exp", "set-1")
    _fails(CreateAbExperimentRequest, "name", name="  ", evaluation_set_id="s")
    _fails(CreateAbExperimentRequest, "evaluation_set_id", name="n", evaluation_set_id="  ")


def test_ab_update_and_variant_validators() -> None:
    assert UpdateAbExperimentRequest(name=None).name is None
    assert UpdateAbExperimentRequest(name=" X ").name == "X"
    _fails(UpdateAbExperimentRequest, "name", name="   ")
    assert CreateAbVariantRequest(label=" A ").label == "A"
    _fails(CreateAbVariantRequest, "label", label="   ")


# ── bots ──────────────────────────────────────────────────────────────────────


def test_bot_installation_update_normalises_display_name() -> None:
    assert BotInstallationUpdateRequest(display_name=None).display_name is None
    assert BotInstallationUpdateRequest(display_name="  Helper ").display_name == "Helper"
    assert BotInstallationUpdateRequest(display_name="   ").display_name is None


def test_bot_oauth_start_redirect_uri_and_scopes() -> None:
    assert BotSlackOAuthStartRequest(redirect_uri=None).redirect_uri is None
    assert BotSlackOAuthStartRequest(redirect_uri="  ").redirect_uri is None
    assert BotSlackOAuthStartRequest(redirect_uri=" https://x/cb ").redirect_uri == "https://x/cb"
    req = BotSlackOAuthStartRequest(scopes=["chat:write", " chat:write ", "", "app"])
    assert req.scopes == ["chat:write", "app"]
    assert BotSlackOAuthStartRequest(scopes=None).scopes is None


# ── sso ───────────────────────────────────────────────────────────────────────


def test_sso_domain_normalisation_and_rejection() -> None:
    assert UpsertSSOConfigRequest(domain=" @Company.COM ").domain == "company.com"
    _fails(UpsertSSOConfigRequest, "domain", domain="   ")
    message = _fails(UpsertSSOConfigRequest, "domain", domain="@abc")
    assert "valid email domain" in message
    assert "valid email domain" in _fails(UpsertSSOConfigRequest, "domain", domain="nodot")


# ── pure helpers ──────────────────────────────────────────────────────────────


def test_metric_float_accepts_numbers_only() -> None:
    assert _metric_float({"a": 3}, "a") == 3.0
    assert _metric_float({"a": 0.25}, "a") == 0.25
    assert _metric_float({"a": True}, "a") is None
    assert _metric_float({"a": None}, "a") is None
    assert _metric_float({}, "a") is None
    assert _metric_float({"a": "0.5"}, "a") is None


def test_can_resend_handles_naive_and_aware_timestamps() -> None:
    assert can_resend(None) is True
    old = datetime.now(UTC) - timedelta(days=2)
    recent = datetime.now(UTC) - timedelta(seconds=1)
    assert can_resend(old) is True and can_resend(recent) is False
    assert can_resend(old.replace(tzinfo=None)) is True
    assert can_resend(recent.replace(tzinfo=None)) is False


def test_team_service_display_names_and_status() -> None:
    assert TeamService.display_name_for_email("ada_lovelace-x@e.com") == "Ada Lovelace X"
    assert TeamService.display_name_for_email("@e.com") == "Rudix User"
    assert TeamService.display_name_for_email("--@e.com") == "Rudix User"
    assert TeamService.normalize_email("  A@B.com ") == "a@b.com"
    assert TeamService.invited_external_auth_id().startswith("invite::")

    assert TeamService.resolve_member_name(None) == "Unknown user"
    named = SimpleNamespace(display_name=" Ada ", email="a@e.com")
    blank = SimpleNamespace(display_name="  ", email="a@e.com")
    assert TeamService.resolve_member_name(named) == "Ada"  # type: ignore[arg-type]
    assert TeamService.resolve_member_name(blank) == "a@e.com"  # type: ignore[arg-type]

    invited = SimpleNamespace(
        user=SimpleNamespace(
            external_auth_id="invite::1",
            is_active=True,
            hashed_password=None,
            email_verified_at=None,
        )
    )
    active = SimpleNamespace(user=SimpleNamespace(external_auth_id="auth0|1", is_active=True))
    disabled = SimpleNamespace(user=SimpleNamespace(external_auth_id="invite::2", is_active=False))
    assert TeamService.resolve_member_status(disabled) == "disabled"  # type: ignore[arg-type]
    assert TeamService.resolve_member_status(invited) == "invited"  # type: ignore[arg-type]
    assert TeamService.resolve_member_status(active) == "active"  # type: ignore[arg-type]
    assert TeamService.resolve_member_status(SimpleNamespace(user=None)) == "active"  # type: ignore[arg-type]
