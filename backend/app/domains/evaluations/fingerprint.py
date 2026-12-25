"""Run fingerprint: what a run measured, as a typed value with a stable hash (R18-01).

The fingerprint answers "can these two runs be compared, and if not, why". It is stored in
``evaluation_runs.fingerprint`` (JSON); ``digest()`` is stored in ``evaluation_runs.config_hash``
(equal hashes mean the runs are comparable). This module only builds, hashes and compares
fingerprints; later packages fill the fields from real run data (R18-02 and R18-03 set the
executor, dataset version and profiles).

Rules: every field is optional (a run created by the old path has an empty fingerprint), no
field holds free text, secrets or document content, and the hash is independent of key order.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

FINGERPRINT_SCHEMA_VERSION = 1


def canonical_json(value: Any) -> str:
    """Deterministic JSON text: sorted keys, no whitespace, non-ASCII kept."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def hash_json(value: Any) -> str:
    """SHA-256 hex digest of the canonical JSON form of ``value``."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def hash_retrieval_settings(settings: Mapping[str, Any]) -> str:
    """Hash of the retrieval settings a run used (top_k, rerank, thresholds, overrides)."""
    return hash_json(dict(settings))


class RunFingerprint(BaseModel):
    """Everything that decides whether two runs measured the same thing."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = FINGERPRINT_SCHEMA_VERSION
    application_version: str | None = Field(default=None, max_length=64)
    dataset_version: int | None = Field(default=None, ge=1)
    executor: str | None = Field(default=None, max_length=64)
    prompt_template_version: int | None = Field(default=None, ge=1)
    rag_profile_version: int | None = Field(default=None, ge=1)
    chunking_profile_version: int | None = Field(default=None, ge=1)
    answer_model: str | None = Field(default=None, max_length=128)
    rerank_model: str | None = Field(default=None, max_length=128)
    judge_provider: str | None = Field(default=None, max_length=64)
    judge_model: str | None = Field(default=None, max_length=128)
    judge_rubric_versions: str | None = Field(default=None, max_length=256)
    judge_limits: str | None = Field(default=None, max_length=64)
    embedding_model: str | None = Field(default=None, max_length=128)
    index_generation: str | None = Field(default=None, max_length=64)
    judge_prompt_version: str | None = Field(default=None, max_length=64)
    retrieval_settings_hash: str | None = Field(default=None, min_length=64, max_length=64)

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def digest(self) -> str:
        return hash_json(self.to_json())


def build_fingerprint(**fields: Any) -> RunFingerprint:
    """Build a fingerprint; unknown keys are rejected so a typo cannot be silently dropped."""
    return RunFingerprint(**fields)


def parse_fingerprint(raw: Mapping[str, Any] | None) -> RunFingerprint:
    """Read a stored fingerprint; a missing or older-shaped one reads as an empty fingerprint."""
    if not raw:
        return RunFingerprint()
    known = RunFingerprint.model_fields.keys()
    return RunFingerprint(**{key: value for key, value in raw.items() if key in known})


def differing_fields(left: RunFingerprint, right: RunFingerprint) -> list[str]:
    """Names of the fields on which two fingerprints disagree, in declaration order."""
    left_json, right_json = left.to_json(), right.to_json()
    return [name for name in left_json if left_json[name] != right_json[name]]
