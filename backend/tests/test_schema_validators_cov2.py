"""Coverage round 2: request-schema validators (memory, governance, prompts, accounts, team)."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.domains.admin.schemas.chunking_profiles import (
    ChunkingProfileConfigInput,
    ChunkingProfileCreateRequest,
    ReindexWithProfileRequest,
)
from app.domains.admin.schemas.governance import (
    ExternalMCPServerPolicy,
    GovernancePolicyUpdateRequest,
    MCPServerAuthType,
)
from app.domains.admin.schemas.portability import WorkspaceExportRequest, WorkspaceImportRequest
from app.domains.ai.providers.capability_registry import ModelCapabilityRegistry
from app.domains.auth.schemas.auth import AuthLoginRequest
from app.domains.memory.schemas.memory import (
    CreateWorkflowRequest,
    UpdateWorkflowRequest,
    UpsertMemoryPreferenceRequest,
    WorkflowStepIn,
)
from app.domains.prompt_templates.schemas.prompt_templates import (
    CreatePromptTemplateDraftRequest,
    PromptTemplatePreviewRequest,
    PromptTemplateVariableDefinition,
    PublishPromptTemplateVersionRequest,
    RollbackPromptTemplateRequest,
    UpdatePromptTemplateVersionRequest,
    validate_prompt_template_key,
    validate_prompt_template_state,
)
from app.domains.service_accounts.schemas.service_accounts import (
    CreateServiceAccountRequest,
    CreateServiceAccountTokenRequest,
    UpdateServiceAccountRequest,
)
from app.domains.team.schemas.invitations import AcceptInvitationRequest
from app.domains.team.schemas.team import InviteTeamMemberRequest

COLLECTION_ID = str(uuid4())


def _error_text(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return str(exc.value)


# ---- memory ---------------------------------------------------------------------------------


def test_workflow_step_validators() -> None:
    step = WorkflowStepIn(label="  Step  ", query_template="  find policy  ")
    assert (step.label, step.query_template) == ("Step", "find policy")
    assert WorkflowStepIn(label="x", query_template="   ").query_template is None
    assert WorkflowStepIn(label="x").query_template is None
    assert WorkflowStepIn(label="x", collection_ids=[COLLECTION_ID.upper()]).collection_ids == [
        COLLECTION_ID
    ]
    with pytest.raises(ValidationError) as exc:
        WorkflowStepIn(label="x", collection_ids=["nope"])
    assert "Invalid collection_id" in _error_text(exc)
    for sensitive in ("mail me at a@b.io", "password: hunter2", "Authorization Bearer abc.def"):
        with pytest.raises(ValidationError) as exc:
            WorkflowStepIn(label="x", query_template=sensitive)
        assert "must not contain sensitive data" in _error_text(exc)


def test_create_workflow_validators() -> None:
    request = CreateWorkflowRequest(
        name="  Review  ",
        description="  desc  ",
        role_scope=["admin", "viewer", "admin"],
        collection_scope_ids=[COLLECTION_ID],
    )
    assert request.name == "Review"
    assert request.description == "desc"
    assert request.role_scope == ["admin", "viewer"]
    assert request.collection_scope_ids == [COLLECTION_ID]
    assert CreateWorkflowRequest(name="n").description is None
    assert CreateWorkflowRequest(name="n").role_scope is None
    assert CreateWorkflowRequest(name="n").collection_scope_ids is None
    with pytest.raises(ValidationError) as exc:
        CreateWorkflowRequest(name="n", role_scope=["root"])
    assert "Unknown role" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        CreateWorkflowRequest(name="n", collection_scope_ids=["bad"])
    assert "Invalid collection_id" in _error_text(exc)
    with pytest.raises(ValidationError):
        CreateWorkflowRequest(name="token=abc123")
    with pytest.raises(ValidationError):
        CreateWorkflowRequest(name="n", description="api_key: sk-1")


def test_update_workflow_validators() -> None:
    assert UpdateWorkflowRequest().name is None
    assert UpdateWorkflowRequest().description is None
    updated = UpdateWorkflowRequest(name=" New ", description=" d ")
    assert (updated.name, updated.description) == ("New", "d")
    with pytest.raises(ValidationError):
        UpdateWorkflowRequest(name="secret: shh")
    with pytest.raises(ValidationError):
        UpdateWorkflowRequest(description="reach me@example.com")


def test_memory_preference_validators() -> None:
    assert UpsertMemoryPreferenceRequest().preferred_collection_ids is None
    assert UpsertMemoryPreferenceRequest().extra_defaults is None
    ok = UpsertMemoryPreferenceRequest(
        preferred_collection_ids=[COLLECTION_ID], extra_defaults={"tone": "formal", "n": 3}
    )
    assert ok.preferred_collection_ids == [COLLECTION_ID]
    with pytest.raises(ValidationError) as exc:
        UpsertMemoryPreferenceRequest(preferred_collection_ids=["bad"])
    assert "Invalid collection_id" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpsertMemoryPreferenceRequest(extra_defaults={f"k{i}": i for i in range(21)})
    assert "must not exceed 20 keys" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpsertMemoryPreferenceRequest(extra_defaults={"k": ["list"]})
    assert "scalar" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpsertMemoryPreferenceRequest(extra_defaults={"k": "x" * 513})
    assert "512 characters" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpsertMemoryPreferenceRequest(extra_defaults={"k": "token: abc"})
    assert "sensitive data" in _error_text(exc)


# ---- governance -----------------------------------------------------------------------------


def _server(**overrides: Any) -> ExternalMCPServerPolicy:
    data: dict[str, Any] = {"server_id": "docs-server", "base_url": "https://mcp.example.com"}
    data.update(overrides)
    return ExternalMCPServerPolicy(**data)


def test_external_mcp_server_policy_normalises_lists() -> None:
    server = _server(
        allow_tools="a, b,,a",
        read_only_tools=["x", " x ", ""],
        side_effect_tools=None,
        required_roles="Admin, owner,admin",
    )
    assert server.allow_tools == ["a", "b"]
    assert server.read_only_tools == ["x"]
    assert server.side_effect_tools == []
    assert server.required_roles == ["admin", "owner"]
    assert _server(required_roles=["viewer"]).required_roles == ["viewer"]
    with pytest.raises(ValidationError) as exc:
        _server(allow_tools=5)
    assert "comma-separated string or list" in _error_text(exc)


def test_external_mcp_server_policy_rejects_bad_roles() -> None:
    assert _server(required_roles=None).required_roles == []  # type: ignore[arg-type]  # before-validator maps None
    with pytest.raises(ValidationError) as exc:
        _server(required_roles=7)
    assert "required_roles must be a comma-separated string or list" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _server(required_roles="superuser")
    assert "unsupported role" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _server(required_roles=" , ")
    assert "at least one role" in _error_text(exc)


def test_external_mcp_server_policy_consistency_rules() -> None:
    with pytest.raises(ValidationError) as exc:
        _server(auth_type=MCPServerAuthType.header, auth_secret_ref="vault/x")
    assert "auth_header_name is required" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _server(auth_type=MCPServerAuthType.bearer)
    assert "auth_secret_ref is required" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        _server(read_only_tools=["a", "b"], side_effect_tools=["b", "c"])
    assert "cannot appear in both" in _error_text(exc)
    assert (
        _server(
            auth_type=MCPServerAuthType.header, auth_header_name="X-Key", auth_secret_ref="vault/x"
        ).auth_header_name
        == "X-Key"
    )


def test_governance_update_request_validators() -> None:
    assert GovernancePolicyUpdateRequest(allowed_tool_names=None).allowed_tool_names is None
    request = GovernancePolicyUpdateRequest(allowed_tool_names=[" a ", "", "a", "b"])
    assert request.allowed_tool_names == ["a", "b"]
    with pytest.raises(ValidationError) as exc:
        GovernancePolicyUpdateRequest(allowed_tool_names=[], allow_side_effect_tools=True)
    assert "side_effect_warning_acknowledged must be true" in _error_text(exc)
    acknowledged = GovernancePolicyUpdateRequest(
        allowed_tool_names=[], allow_side_effect_tools=True, side_effect_warning_acknowledged=True
    )
    assert acknowledged.allowed_tool_names == []


# ---- prompt templates -----------------------------------------------------------------------


def test_prompt_template_request_validators() -> None:
    var = PromptTemplateVariableDefinition(name=" topic ".strip(), description="  ")
    assert var.description is None
    assert PromptTemplateVariableDefinition(name="x", description=" d ").description == "d"
    assert PromptTemplateVariableDefinition(name="x").description is None

    assert CreatePromptTemplateDraftRequest().change_note is None
    assert CreatePromptTemplateDraftRequest(change_note="  ").change_note is None
    assert CreatePromptTemplateDraftRequest(change_note=" n ").change_note == "n"
    assert PublishPromptTemplateVersionRequest().change_note is None
    assert PublishPromptTemplateVersionRequest(change_note="  ").change_note is None
    assert PublishPromptTemplateVersionRequest(change_note=" n ").change_note == "n"
    assert RollbackPromptTemplateRequest(version_number=1).change_note is None
    assert RollbackPromptTemplateRequest(version_number=1, change_note=" ").change_note is None
    assert RollbackPromptTemplateRequest(version_number=1, change_note=" n ").change_note == "n"

    with pytest.raises(ValidationError) as exc:
        UpdatePromptTemplateVersionRequest(content="   ")
    assert "content must not be blank" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpdatePromptTemplateVersionRequest()
    assert "At least one update field is required" in _error_text(exc)
    kept = UpdatePromptTemplateVersionRequest(content=" body ", change_note="  ")
    assert kept.content == " body "
    assert kept.change_note is None
    assert UpdatePromptTemplateVersionRequest(change_note=" n ").change_note == "n"

    assert PromptTemplatePreviewRequest().content is None
    assert PromptTemplatePreviewRequest(content="Hi {{name}}").content == "Hi {{name}}"
    with pytest.raises(ValidationError) as exc:
        PromptTemplatePreviewRequest(content="  ")
    assert "content must not be blank" in _error_text(exc)


def test_prompt_template_key_and_state_helpers() -> None:
    assert validate_prompt_template_key(" answer_generation ") == "answer_generation"
    assert validate_prompt_template_state(" draft ") == "draft"
    with pytest.raises(ValueError, match="Unsupported prompt template key"):
        validate_prompt_template_key("nope")
    with pytest.raises(ValueError, match="Unsupported prompt template state"):
        validate_prompt_template_state("nope")


# ---- service accounts -----------------------------------------------------------------------


def test_service_account_validators() -> None:
    created = CreateServiceAccountRequest(
        name="  ci  ", environment="ci", scopes=["documents:read", "documents:read"]
    )
    assert created.name == "ci"
    assert created.scopes == ["documents:read"]
    with pytest.raises(ValidationError) as exc:
        CreateServiceAccountRequest(name="  ")
    assert "name must not be blank" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        CreateServiceAccountRequest(name="x", environment="moon")
    assert "environment must be one of" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        CreateServiceAccountRequest(name="x", scopes=["root"])
    assert "unknown scopes" in _error_text(exc)

    assert UpdateServiceAccountRequest().name is None
    assert UpdateServiceAccountRequest().environment is None
    assert UpdateServiceAccountRequest(name=" n ", environment="staging").name == "n"
    with pytest.raises(ValidationError) as exc:
        UpdateServiceAccountRequest(name="   ")
    assert "name must not be blank" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        UpdateServiceAccountRequest(environment="moon")
    assert "environment must be one of" in _error_text(exc)

    assert CreateServiceAccountTokenRequest(name=" t ").name == "t"
    with pytest.raises(ValidationError) as exc:
        CreateServiceAccountTokenRequest(name="  ")
    assert "name must not be blank" in _error_text(exc)


# ---- team / invitations / auth --------------------------------------------------------------


def test_team_and_invitation_validators() -> None:
    invite = InviteTeamMemberRequest(email="  Dev@Example.COM ", name="  ")
    assert invite.email == "dev@example.com"
    assert invite.name is None
    assert InviteTeamMemberRequest(email="a@b.io").name is None
    assert InviteTeamMemberRequest(email="a@b.io", name=" Ann ").name == "Ann"
    for bad in ("nodomain", "@x.io", "xy@"):
        with pytest.raises(ValidationError) as exc:
            InviteTeamMemberRequest(email=bad)
        assert "email must be a valid address" in _error_text(exc)

    token = "t" * 40
    assert AcceptInvitationRequest(token=f"  {token}  ").token == token
    with pytest.raises(ValidationError) as exc:
        AcceptInvitationRequest(token=" " * 40)
    assert "token must not be empty" in _error_text(exc)

    assert AuthLoginRequest(email=" A@B.io ", password="x").email == "a@b.io"
    with pytest.raises(ValidationError) as exc:
        AuthLoginRequest(email="nope", password="x")
    assert "email must be a valid address" in _error_text(exc)


# ---- chunking profiles / portability / capability registry ----------------------------------


def test_chunking_profile_validators() -> None:
    with pytest.raises(ValidationError) as exc:
        ChunkingProfileConfigInput(chunk_size_tokens=200, chunk_overlap_tokens=300)
    assert "must be smaller than chunk_size_tokens" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        ChunkingProfileConfigInput(strategy="no_such_strategy")
    assert "Unknown chunking strategy" in _error_text(exc)

    config = ChunkingProfileConfigInput()
    created = ChunkingProfileCreateRequest(name="My Profile!", config=config)
    assert created.slug == "my-profile"
    short = ChunkingProfileCreateRequest(name="a", config=config)
    assert short.slug == "profile-a"
    blank = ChunkingProfileCreateRequest(name="!!!", config=config)
    assert blank.slug == "profile"
    explicit = ChunkingProfileCreateRequest(name="n", slug="custom-slug", config=config)
    assert explicit.slug == "custom-slug"


def test_reindex_with_profile_validators() -> None:
    assert ReindexWithProfileRequest(ocr_languages=[" EN ", "de", "en", ""]).ocr_languages == [
        "en",
        "de",
    ]
    with pytest.raises(ValidationError) as exc:
        ReindexWithProfileRequest(ocr_languages=["xx-not-a-language"])
    assert "Unsupported OCR language" in _error_text(exc)
    with pytest.raises(ValidationError) as exc:
        ReindexWithProfileRequest(
            chunking_profile_id="p", chunking_profile_config=ChunkingProfileConfigInput()
        )
    assert "either chunking_profile_id or chunking_profile_config" in _error_text(exc)


def test_portability_validators() -> None:
    request = WorkspaceExportRequest(sections=["collections", "settings", "collections"])
    assert request.sections == ["collections", "settings"]
    with pytest.raises(ValidationError) as exc:
        WorkspaceExportRequest.model_validate({"from": date(2026, 2, 1), "to": date(2026, 1, 1)})
    assert "from must be less than or equal to to" in _error_text(exc)
    ok = WorkspaceExportRequest.model_validate({"from": date(2026, 1, 1), "to": date(2026, 1, 1)})
    assert ok.from_date == ok.to_date
    with pytest.raises(ValidationError) as exc:
        WorkspaceImportRequest(artifact={})
    assert "artifact must not be empty" in _error_text(exc)
    assert WorkspaceImportRequest(artifact={"a": 1}).apply is False


def test_validators_accept_explicit_nulls() -> None:
    """Defaults are not validated, so pass ``None`` explicitly to run the validators."""
    assert WorkflowStepIn(label="x", query_template=None).query_template is None
    workflow = CreateWorkflowRequest(
        name="n", description=None, role_scope=None, collection_scope_ids=None
    )
    assert (workflow.description, workflow.role_scope, workflow.collection_scope_ids) == (
        None,
        None,
        None,
    )
    update = UpdateWorkflowRequest(name=None, description=None)
    assert (update.name, update.description) == (None, None)
    preference = UpsertMemoryPreferenceRequest(preferred_collection_ids=None, extra_defaults=None)
    assert preference.extra_defaults is None
    assert PromptTemplateVariableDefinition(name="x", description=None).description is None
    assert CreatePromptTemplateDraftRequest(change_note=None).change_note is None
    assert PublishPromptTemplateVersionRequest(change_note=None).change_note is None
    assert RollbackPromptTemplateRequest(version_number=2, change_note=None).change_note is None
    assert PromptTemplatePreviewRequest(content=None).content is None
    prompt_update = UpdatePromptTemplateVersionRequest(content=None, change_note=None, variables=[])
    assert prompt_update.variables == []
    account = UpdateServiceAccountRequest(name=None, environment=None)
    assert (account.name, account.environment) == (None, None)
    assert InviteTeamMemberRequest(email="a@b.io", name=None).name is None
    assert ChunkingProfileConfigInput(strategy="token_recursive").strategy == "token_recursive"


def test_capability_registry_require_returns_registered_model() -> None:
    from app.domains.ai.providers.capability_registry import UnknownModelError

    registry = ModelCapabilityRegistry()
    with pytest.raises(UnknownModelError, match="not registered"):
        registry.require("openai", "ghost-model")

    class _Capability:
        provider = "openai"
        model_name = "m1"

    registry.register(_Capability())  # type: ignore[arg-type]
    assert registry.require("openai", "m1").model_name == "m1"
