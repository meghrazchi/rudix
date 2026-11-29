"""Coverage round 2: validators of the model provider settings update request."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.model_provider.schemas.model_provider import UpdateModelProviderSettingsRequest


def _rejects(message: str, **data: object) -> None:
    with pytest.raises(ValidationError) as info:
        UpdateModelProviderSettingsRequest(**data)  # type: ignore[arg-type]
    assert message in str(info.value)


@pytest.mark.parametrize("field", ["provider", "llm_model", "embedding_model", "fallback_model"])
def test_text_fields_are_trimmed_and_blank_values_rejected(field: str) -> None:
    assert getattr(UpdateModelProviderSettingsRequest(**{field: "  value "}), field) == "value"
    assert getattr(UpdateModelProviderSettingsRequest(**{field: None}), field) is None
    _rejects(f"{field} must not be blank", **{field: "   "})


def test_disabled_models_are_normalised_and_validated() -> None:
    request = UpdateModelProviderSettingsRequest(disabled_models=[" a ", "b"])
    assert request.disabled_models == ["a", "b"]
    assert UpdateModelProviderSettingsRequest(disabled_models=None).disabled_models is None
    _rejects("entries must not be blank", disabled_models=["a", " "])
    _rejects("exceeds 255 characters", disabled_models=["x" * 256])
    _rejects("must not contain duplicates", disabled_models=["a", " a"])
