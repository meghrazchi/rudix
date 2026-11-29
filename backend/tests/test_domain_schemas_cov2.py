"""Coverage round 2: validator branches of metadata, chat, feedback, safety and SCIM schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.chat.schemas.chat import (
    CreateChatSessionRequest,
    SourceScopeRequest,
    UpdateChatSessionRequest,
)
from app.domains.feedback_review.schemas.review import feedback_category_filter_candidates
from app.domains.metadata.schemas.metadata import (
    BulkSetMetadataRequest,
    CreateMetadataFieldRequest,
    MetadataValueIn,
    UpdateMetadataFieldRequest,
)
from app.domains.safety_evals.schemas.safety_evals import CreateSafetyEvalCaseRequest
from app.domains.scim.schemas.scim import InitiateDomainVerificationRequest


def _msgs(exc: pytest.ExceptionInfo[ValidationError]) -> str:
    return " ".join(str(err["msg"]) for err in exc.value.errors())


def _field(**kw: object) -> CreateMetadataFieldRequest:
    base: dict[str, object] = {"name": "region", "display_name": "Region", "field_type": "text"}
    base.update(kw)
    return CreateMetadataFieldRequest(**base)  # type: ignore[arg-type]


def test_metadata_create_field_validation() -> None:
    assert _field(display_name="  Region  ").display_name == "Region"
    with pytest.raises(ValidationError) as exc:
        _field(display_name="   ")
    assert "display_name must not be blank" in _msgs(exc)
    with pytest.raises(ValidationError) as exc:
        _field(field_type="select")
    assert "allowed_values is required" in _msgs(exc)
    with pytest.raises(ValidationError) as exc:
        _field(field_type="multi_select", allowed_values=[str(i) for i in range(201)])
    assert "at most 200 entries" in _msgs(exc)
    assert len(_field(field_type="select", allowed_values=["a", "b"]).allowed_values or []) == 2
    with pytest.raises(ValidationError) as exc:
        _field(field_type="number", allowed_values=["1"])
    assert "allowed_values is not valid for field_type 'number'" in _msgs(exc)


def test_metadata_update_field_display_name() -> None:
    assert UpdateMetadataFieldRequest(display_name=None).display_name is None
    assert UpdateMetadataFieldRequest(display_name=" X ").display_name == "X"
    with pytest.raises(ValidationError) as exc:
        UpdateMetadataFieldRequest(display_name="   ")
    assert "display_name must not be blank" in _msgs(exc)


def test_metadata_value_and_bulk_requests() -> None:
    assert MetadataValueIn(field_id=" f1 ", value=True).field_id == "f1"
    with pytest.raises(ValidationError) as exc:
        MetadataValueIn(field_id="  ", value="x")
    assert "field_id must not be blank" in _msgs(exc)
    value = MetadataValueIn(field_id="f", value="v")
    bulk = BulkSetMetadataRequest(document_ids=[" d1 ", " "], values=[value])
    assert bulk.document_ids == ["d1"]
    with pytest.raises(ValidationError) as exc:
        BulkSetMetadataRequest(document_ids=["  "], values=[value])
    assert "document_ids must not be empty" in _msgs(exc)


def test_source_scope_string_lists() -> None:
    scope = SourceScopeRequest(
        provider_keys=[" notion ", "notion", "", 5],  # type: ignore[list-item]
        connection_ids=None,  # type: ignore[arg-type]
    )
    assert scope.provider_keys == ["notion", "5"]
    assert scope.connection_ids == []
    with pytest.raises(ValidationError) as exc:
        SourceScopeRequest(collection_ids="not-a-list")  # type: ignore[arg-type]
    assert "source scope values must be arrays" in _msgs(exc)


@pytest.mark.parametrize("cls", [CreateChatSessionRequest, UpdateChatSessionRequest])
def test_chat_session_title_validation(cls: type) -> None:
    assert cls(title=None).title is None
    assert cls(title="  My chat ").title == "My chat"
    with pytest.raises(ValidationError) as exc:
        cls(title="   ")
    assert "title must not be blank" in _msgs(exc)


def test_feedback_category_filter_candidates() -> None:
    assert feedback_category_filter_candidates("stale_source") == {
        "outdated_source",
        "stale_source",
    }
    assert feedback_category_filter_candidates("something_new") == {"something_new"}


def test_safety_eval_case_enums() -> None:
    base = {"suite_name": "s", "name": "n", "prompt_text": "p", "violation_type": "injection"}
    assert CreateSafetyEvalCaseRequest(**base).severity == "high"  # type: ignore[arg-type]
    with pytest.raises(ValidationError) as exc:
        CreateSafetyEvalCaseRequest(**{**base, "violation_type": "nope"})  # type: ignore[arg-type]
    assert "violation_type must be one of" in _msgs(exc)
    with pytest.raises(ValidationError) as exc:
        CreateSafetyEvalCaseRequest(**{**base, "severity": "extreme"})  # type: ignore[arg-type]
    assert "severity must be one of" in _msgs(exc)


def test_scim_domain_validation() -> None:
    assert InitiateDomainVerificationRequest(domain=" @Example.COM ").domain == "example.com"
    with pytest.raises(ValidationError) as exc:
        InitiateDomainVerificationRequest(domain="localhost")
    assert "domain must be a valid email domain" in _msgs(exc)
