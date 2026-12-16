"""Run fingerprint: typed schema, stable hash, comparison (1.8.0, R18-01)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.evaluations.fingerprint import (
    FINGERPRINT_SCHEMA_VERSION,
    RunFingerprint,
    build_fingerprint,
    canonical_json,
    differing_fields,
    hash_json,
    hash_retrieval_settings,
    parse_fingerprint,
)


def test_canonical_json_ignores_key_order_and_whitespace() -> None:
    assert canonical_json({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
    assert hash_json({"b": 1, "a": 2}) == hash_json({"a": 2, "b": 1})
    assert hash_json({"a": 1}) != hash_json({"a": 2})
    assert len(hash_json({})) == 64


def test_retrieval_settings_hash_depends_on_values() -> None:
    first = hash_retrieval_settings({"top_k": 5, "rerank": True})
    assert first == hash_retrieval_settings({"rerank": True, "top_k": 5})
    assert first != hash_retrieval_settings({"top_k": 6, "rerank": True})


def test_fingerprint_digest_is_stable_and_sensitive() -> None:
    settings_hash = hash_retrieval_settings({"top_k": 5})
    one = build_fingerprint(
        executor="rag", dataset_version=3, answer_model="m1", retrieval_settings_hash=settings_hash
    )
    same = build_fingerprint(
        retrieval_settings_hash=settings_hash, answer_model="m1", dataset_version=3, executor="rag"
    )
    other = build_fingerprint(
        executor="rag", dataset_version=4, answer_model="m1", retrieval_settings_hash=settings_hash
    )
    assert one.digest() == same.digest() != other.digest()
    assert one.to_json()["schema_version"] == FINGERPRINT_SCHEMA_VERSION


def test_unknown_and_invalid_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        build_fingerprint(typo_field="x")
    with pytest.raises(ValidationError):
        build_fingerprint(dataset_version=0)
    with pytest.raises(ValidationError):
        build_fingerprint(retrieval_settings_hash="short")
    with pytest.raises(ValidationError):
        RunFingerprint().model_copy().__setattr__("executor", "x")


def test_parse_reads_missing_and_older_shapes() -> None:
    assert parse_fingerprint(None) == RunFingerprint()
    assert parse_fingerprint({}) == RunFingerprint()
    parsed = parse_fingerprint({"executor": "rag", "retired_field": "ignored"})
    assert parsed.executor == "rag"
    stored = build_fingerprint(embedding_model="e1", index_generation="g2")
    assert parse_fingerprint(stored.to_json()) == stored


def test_differing_fields_names_what_changed() -> None:
    left = build_fingerprint(executor="rag", answer_model="m1", judge_model="j1")
    right = build_fingerprint(executor="rag", answer_model="m2")
    assert differing_fields(left, right) == ["answer_model", "judge_model"]
    assert differing_fields(left, left) == []
