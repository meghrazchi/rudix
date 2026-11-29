"""Coverage round 2: governance policy updates, audit helpers, bundle markdown."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domains.admin.schemas.governance import GovernancePolicyUpdateRequest
from app.domains.admin.schemas.troubleshooting_bundle import (
    BundleConfigFingerprint,
    BundleIdentifiers,
    BundleRedactionConfig,
    TroubleshootingBundleResponse,
)
from app.domains.admin.services import audit_service
from app.domains.admin.services.audit_service import AuditLogService, sanitize_metadata
from app.domains.admin.services.governance_service import GovernancePolicyService
from app.domains.admin.services.troubleshooting_bundle_service import (
    TroubleshootingBundleService,
)

# ------------------------------------------------------------------ governance


def _service() -> GovernancePolicyService:
    return GovernancePolicyService(repository=SimpleNamespace())  # type: ignore[arg-type]


def test_sanitize_allowed_tools_filters_blank_unknown_and_duplicate_names() -> None:
    service = _service()
    known = service._default_allowed_tool_names()[0]
    assert service._sanitize_allowed_tools(None) == []
    assert service._sanitize_allowed_tools([]) == []
    assert service._sanitize_allowed_tools(["  ", "nope", f" {known} ", known]) == [known]


def test_resolve_state_falls_back_to_default_tools_when_stored_list_is_unusable() -> None:
    service = _service()
    stored = service._resolve_state(None)
    assert stored.allowed_tool_names == service._default_allowed_tool_names()
    row = SimpleNamespace(
        allowed_tool_names_json=["unknown-tool"],
        external_mcp_servers_json=None,
        agentic_mode_enabled=True,
        mcp_exposure_enabled=False,
        allow_side_effect_tools=False,
        max_steps=None,
        max_tool_calls_per_run=None,
        max_tool_timeout_ms=None,
        max_tool_input_bytes=None,
        max_tool_output_bytes=None,
        max_tool_retry_attempts=None,
        max_total_tokens=None,
        max_total_cost_usd=None,
        local_only_mode=False,
        cloud_fallback_allowed=True,
        allowed_provider_profiles_json=None,
        admin_only_model_selection=False,
        retention_warning_acknowledged=False,
        audit_log_retention_days=None,
    )
    resolved = service._resolve_state(row)
    assert resolved.allowed_tool_names == stored.allowed_tool_names
    assert resolved.agentic_mode_enabled is True


def test_apply_update_rejects_unknown_and_unacknowledged_side_effect_tools() -> None:
    service = _service()
    state = service._resolve_state(None)
    with pytest.raises(ValueError, match="Unsupported tool names: bogus, zzz"):
        service._apply_update(
            current_state=state,
            payload=GovernancePolicyUpdateRequest(allowed_tool_names=["zzz", "bogus"]),
        )
    side_effect_tool = next(
        spec.name
        for spec in service._tool_specs
        if spec.name not in service._default_allowed_tool_names()
    )
    with pytest.raises(ValueError, match="require allow_side_effect_tools=true"):
        service._apply_update(
            current_state=state,
            payload=GovernancePolicyUpdateRequest(allowed_tool_names=[side_effect_tool]),
        )
    with pytest.raises(ValueError, match="side_effect_warning_acknowledged must be true"):
        service._apply_update(
            current_state=state,
            payload=GovernancePolicyUpdateRequest(
                allowed_tool_names=[side_effect_tool], allow_side_effect_tools=True
            ),
        )
    updated = service._apply_update(
        current_state=state,
        payload=GovernancePolicyUpdateRequest(
            allowed_tool_names=[side_effect_tool],
            allow_side_effect_tools=True,
            side_effect_warning_acknowledged=True,
        ),
    )
    assert updated.allowed_tool_names == [side_effect_tool] and updated.allow_side_effect_tools


# ------------------------------------------------------------------ audit helpers


def test_audit_parse_helpers_and_content_redaction() -> None:
    uid = uuid4()
    assert audit_service._parse_resource_id(None) is None
    assert audit_service._parse_resource_id(uid) == uid
    assert audit_service._parse_resource_id(str(uid)) == uid
    assert audit_service._parse_resource_id("not-a-uuid") is None
    cleaned = sanitize_metadata({"content": "   ", "prompt": "secret words", "note": "ok"})
    assert cleaned == {"content": "   ", "prompt": "<redacted:prompt>", "note": "ok"}


@pytest.mark.asyncio
async def test_audit_record_rejects_malformed_identifiers() -> None:
    service = AuditLogService(usage_repository=SimpleNamespace())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="organization_id must be a valid UUID"):
        await service.record(
            None,  # type: ignore[arg-type]
            organization_id="nope",
            user_id=None,
            action="x",
            resource_type="document",
        )
    with pytest.raises(ValueError, match="user_id must be a valid UUID"):
        await service.record(
            None,  # type: ignore[arg-type]
            organization_id=uuid4(),
            user_id="nope",
            action="x",
            resource_type="document",
        )


# ------------------------------------------------------------------ bundle markdown


def test_bundle_markdown_lists_every_fingerprint_field() -> None:
    bundle = TroubleshootingBundleResponse(
        bundle_id="b1",
        generated_at=datetime(2026, 1, 1, tzinfo=UTC),
        exported_by_user_id="u",
        organization_id="o",
        source_type="document",
        source_id="d",
        redaction_config=BundleRedactionConfig(),
        identifiers=BundleIdentifiers(
            bundle_id="b1", source_type="document", source_id="d", organization_id="o"
        ),
        config_fingerprint=BundleConfigFingerprint(
            rag_profile_key="default",
            answer_language_mode="auto",
            collection_ids=["c1", "c2"],
            feature_flags=["f1"],
        ),
    )
    markdown = TroubleshootingBundleService()._build_markdown(bundle)
    assert "- **RAG Profile:** `default`" in markdown
    assert "- **Answer Language Mode:** `auto`" in markdown
    assert "- **Collections:** c1, c2" in markdown
    assert "- **Active Flags:** f1" in markdown
