"""Coverage for cross-field settings rules (rag thresholds, environments, upload)."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.config import Settings

PROD: dict[str, Any] = {
    "api_base_url": "https://api.example.com",
    "frontend_base_url": "https://app.example.com",
    "malware_scan_clamav_host": "clamav",
    "auth_mfa_enabled": False,
}


def make(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def bad(match: str, **kwargs: Any) -> None:
    with pytest.raises(ValueError, match=match):
        make(**kwargs)


def test_rag_threshold_rules() -> None:
    bad("final_top_k must be less", retrieval_final_top_k=10, retrieval_initial_top_k=5)
    bad("rerank_mmr_candidate_count must be", rerank_mmr_candidate_count=2)
    bad("rerank_default_input_candidates must be", rerank_default_input_candidates=2)
    bad("rerank_default_batch_size must be", rerank_default_batch_size=30)
    bad("confidence_high_threshold must be", confidence_high_threshold=0.3)
    bad("confidence_not_found_threshold must be", confidence_not_found_threshold=0.6)
    zero = {
        f"confidence_weight_{n}": 0.0
        for n in (
            "top_similarity",
            "average_similarity",
            "rerank_score",
            "citation_support",
            "agreement",
        )
    }
    bad("weights sum must be > 0", **zero)
    bad("chunk_overlap_tokens must be smaller", chunk_overlap_tokens=900, chunk_size_tokens=700)
    bad(
        "embedding_retry_max_seconds must be",
        embedding_retry_max_seconds=0.2,
        embedding_retry_base_seconds=1.0,
    )
    bad("llm_retry_max_seconds must be", llm_retry_max_seconds=0.2, llm_retry_base_seconds=1.0)
    bad("embedding_batch_max_tokens must be", embedding_batch_max_tokens=100, chunk_size_tokens=700)


def test_active_index_versions_validator() -> None:
    assert make(document_active_index_versions=None).document_active_index_versions == []
    assert make(document_active_index_versions="").document_active_index_versions == []
    parsed = make(document_active_index_versions="v1, v2,v1, ")
    assert parsed.document_active_index_versions == ["v1", "v2"]
    assert make(document_active_index_versions=["a.1"]).document_active_index_versions == ["a.1"]
    bad("CSV string or list", document_active_index_versions=5)
    bad("may contain only", document_active_index_versions="a b!")
    bad("must not include eval-", document_active_index_versions="eval-1")


def test_environment_rules_and_upload_host() -> None:
    prod: dict[str, Any] = {"environment": "production", **PROD, "app_auth_cookie_secure": True}
    bad("sentry_dsn is required", **prod)
    dsn = {"sentry_dsn": "https://k@o.ingest.sentry.io/1"}
    bad("sentry_test_event_enabled must be false", **prod, **dsn, sentry_test_event_enabled=True)
    bad("must be overridden in production", **prod, **dsn, app_auth_secret="dev-insecure-change-me")
    ok = make(
        **prod,
        **dsn,
        app_auth_secret="x" * 40,
        app_auth_auto_provision_users=True,
    )
    assert ok.app_auth_auto_provision_users is False
    stg = make(
        environment="staging",
        **PROD,
        app_auth_auto_provision_users=True,
    )
    assert stg.app_auth_auto_provision_users is False
    assert make(environment="test").feature_expose_config_snapshot is True
    bad(
        "malware_scan_clamav_host must point",
        **{**PROD, "malware_scan_clamav_host": " LocalHost "},
        environment="staging",
        malware_scan_enabled=True,
    )


def test_auth_secret_previous_and_local_embedding_model() -> None:
    bad("must not be empty when set", app_auth_secret_previous="  ")
    bad(
        "must differ from app_auth_secret",
        app_auth_secret="same-secret",
        app_auth_secret_previous="same-secret",
    )
    assert make(app_auth_secret_previous="old").app_auth_secret_previous is not None
    bad(
        "local_embedding_model is required",
        feature_enable_embeddings=True,
        embedding_default_provider="local",
        local_embedding_base_url="http://localhost:11434",
        local_embedding_model="  ",
    )


def test_malware_scan_max_bytes_over_upload_limit() -> None:
    bad("malware_scan_max_bytes must be <=", max_upload_size_mb=1, malware_scan_max_bytes=2_000_000)
