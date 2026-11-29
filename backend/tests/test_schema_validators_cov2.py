"""Validator behaviour of the roles, quality-gate, verified-answer and AI-policy schemas."""

import pytest
from pydantic import ValidationError

from app.domains.ai_response_policy.schemas.ai_response_policy import PolicyEvaluationResult
from app.domains.quality_gates.schemas.quality_gates import (
    CreateQualityGateRequest,
    QualityGateOverrideRequest,
    TriggerQualityGateRunRequest,
    UpdateQualityGateRequest,
)
from app.domains.roles.schemas.roles import CreateCustomRoleRequest, UpdateCustomRoleRequest
from app.domains.verified_answers.schemas.verified_answers import (
    CitationIn,
    CreateFromChatRequest,
    CreateVerifiedAnswerRequest,
    UpdateVerifiedAnswerRequest,
)


def _msg(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return str(exc.value)


def test_create_custom_role_name_validation() -> None:
    assert CreateCustomRoleRequest(name="  Auditor ").name == "Auditor"
    with pytest.raises(ValidationError) as blank:
        CreateCustomRoleRequest(name="   ")
    assert "name must not be blank" in _msg(blank)
    with pytest.raises(ValidationError) as builtin:
        CreateCustomRoleRequest(name="Admin")
    assert "conflicts with a built-in role name" in _msg(builtin)


def test_create_custom_role_base_role_and_permissions() -> None:
    assert CreateCustomRoleRequest(name="x", base_role=None).base_role is None
    assert CreateCustomRoleRequest(name="x", base_role="admin").base_role == "admin"
    with pytest.raises(ValidationError) as bad_base:
        CreateCustomRoleRequest(name="x", base_role="superuser")
    assert "base_role must be one of" in _msg(bad_base)
    with pytest.raises(ValidationError) as bad_perm:
        CreateCustomRoleRequest(name="x", permissions=["nope.nothing"])
    assert "unknown permissions" in _msg(bad_perm)


def test_update_custom_role_validators() -> None:
    update = UpdateCustomRoleRequest()
    assert (update.name, update.base_role, update.permissions) == (None, None, None)
    assert UpdateCustomRoleRequest(name=" Auditor2 ").name == "Auditor2"
    with pytest.raises(ValidationError) as blank:
        UpdateCustomRoleRequest(name="  ")
    assert "name must not be blank" in _msg(blank)
    with pytest.raises(ValidationError) as builtin:
        UpdateCustomRoleRequest(name="owner")
    assert "conflicts with a built-in role name" in _msg(builtin)
    assert UpdateCustomRoleRequest(base_role="member").base_role == "member"
    with pytest.raises(ValidationError) as bad_base:
        UpdateCustomRoleRequest(base_role="root")
    assert "base_role must be one of" in _msg(bad_base)
    with pytest.raises(ValidationError) as bad_perm:
        UpdateCustomRoleRequest(permissions=["bogus.perm"])
    assert "unknown permissions" in _msg(bad_perm)


def test_create_quality_gate_name_and_description() -> None:
    gate = CreateQualityGateRequest(name=" Gate ", description=None)
    assert (gate.name, gate.description) == ("Gate", None)
    assert CreateQualityGateRequest(name="g", description=" d ").description == "d"
    with pytest.raises(ValidationError) as blank_name:
        CreateQualityGateRequest(name="   ")
    assert "name must not be blank" in _msg(blank_name)
    with pytest.raises(ValidationError) as blank_desc:
        CreateQualityGateRequest(name="g", description="   ")
    assert "description must not be blank" in _msg(blank_desc)


def test_update_quality_gate_name() -> None:
    assert UpdateQualityGateRequest().name is None
    assert UpdateQualityGateRequest(name=" n ").name == "n"
    with pytest.raises(ValidationError) as blank:
        UpdateQualityGateRequest(name="  ")
    assert "name must not be blank" in _msg(blank)


def test_trigger_quality_gate_run_ids() -> None:
    empty = TriggerQualityGateRunRequest()
    assert (empty.evaluation_run_id, empty.safety_eval_run_id) == (None, None)
    ok = TriggerQualityGateRunRequest(evaluation_run_id=" a ", safety_eval_run_id=" b ")
    assert (ok.evaluation_run_id, ok.safety_eval_run_id) == ("a", "b")
    with pytest.raises(ValidationError) as ev:
        TriggerQualityGateRunRequest(evaluation_run_id="  ")
    assert "evaluation_run_id must not be blank" in _msg(ev)
    with pytest.raises(ValidationError) as safety:
        TriggerQualityGateRunRequest(safety_eval_run_id="  ")
    assert "safety_eval_run_id must not be blank" in _msg(safety)


def test_override_reason_requires_ten_characters_after_trim() -> None:
    assert QualityGateOverrideRequest(reason="  long enough reason ").reason == "long enough reason"
    with pytest.raises(ValidationError) as short:
        QualityGateOverrideRequest(reason="   short    ")
    assert "reason must be at least 10 characters" in _msg(short)


def test_policy_evaluation_outcome_precedence() -> None:
    assert PolicyEvaluationResult().outcome == "allowed"
    assert PolicyEvaluationResult(warned=True).outcome == "warned"
    assert PolicyEvaluationResult(blocked=True, warned=True).outcome == "blocked"


def test_citation_in_document_id_is_stripped_or_rejected() -> None:
    assert CitationIn(document_id=" doc-1 ").document_id == "doc-1"
    with pytest.raises(ValidationError) as blank:
        CitationIn(document_id="  ")
    assert "document_id must not be blank" in _msg(blank)


def test_create_verified_answer_rejects_blank_text_fields() -> None:
    req = CreateVerifiedAnswerRequest(title=" T ", question=" Q ", answer_text=" A ")
    assert (req.title, req.question, req.answer_text) == ("T", "Q", "A")
    with pytest.raises(ValidationError) as blank:
        CreateVerifiedAnswerRequest(title="  ", question="Q", answer_text="A")
    assert "field must not be blank" in _msg(blank)


def test_create_from_chat_title_stripped_or_rejected() -> None:
    assert CreateFromChatRequest(title=" Hi ").title == "Hi"
    with pytest.raises(ValidationError) as blank:
        CreateFromChatRequest(title="   ")
    assert "title must not be blank" in _msg(blank)


def test_update_verified_answer_text_fields() -> None:
    assert UpdateVerifiedAnswerRequest().title is None
    assert UpdateVerifiedAnswerRequest(answer_text=" new ").answer_text == "new"
    with pytest.raises(ValidationError) as blank:
        UpdateVerifiedAnswerRequest(question="   ")
    assert "field must not be blank" in _msg(blank)
