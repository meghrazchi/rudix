"""Content detectors, data scans, and the outbound guard (1.9.0, R19-05 to R19-07).

Both flags are off by default and are F159 flags, so an organization override can turn them on
for one organization. The topic similarity thresholds are starting points: they are not tuned
on any data, because the replay set of R19-11 uses stand-in models, and they depend on the
embedding model.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class AiContentSettings(BaseModel):
    feature_enable_data_scan_policies_v2: bool = False
    feature_enable_ai_security_inline_guard: bool = False

    # R19-05: detectors.
    ai_security_max_content_detectors: int = Field(default=100, ge=1, le=1000)
    ai_security_regex_max_length: int = Field(default=500, ge=1, le=2000)
    # Time one pattern may spend per 100,000 characters (at most 20 times this per text).
    ai_security_regex_timeout_ms: int = Field(default=200, ge=10, le=5000)
    # Time all samples of one pattern may take together when a detector is saved.
    ai_security_regex_check_timeout_ms: int = Field(default=1000, ge=10, le=10_000)
    ai_security_detector_max_matches: int = Field(default=1000, ge=1, le=100_000)
    ai_security_scan_max_chars: int = Field(default=5_000_000, ge=10_000, le=50_000_000)
    ai_security_finding_max_locations: int = Field(default=50, ge=1, le=500)
    # Topics: cosine similarity from which a passage is high or medium confidence. Untuned.
    ai_security_topic_high_similarity: float = Field(default=0.6, ge=0.0, le=1.0)
    ai_security_topic_medium_similarity: float = Field(default=0.45, ge=0.0, le=1.0)
    ai_security_topic_passage_chars: int = Field(default=1500, ge=200, le=8000)
    # Passages of one text that are compared; more are left out and the result is partial.
    ai_security_topic_max_passages: int = Field(default=200, ge=1, le=2000)
    # Model calls that confirm medium results: per checked text (shared fairly between the
    # topics) and at a time; per organization and day for scans and activity.
    ai_security_topic_confirm_max_per_run: int = Field(default=20, ge=0, le=500)
    ai_security_topic_confirm_parallel: int = Field(default=5, ge=1, le=50)
    ai_security_topic_confirm_max_per_day: int = Field(default=1000, ge=0, le=1_000_000)
    # The same for the chat and agent guard, which never shares its calls with the others.
    ai_security_topic_answer_confirm_max_per_day: int = Field(default=2000, ge=0, le=1_000_000)
    ai_security_topic_answer_confirm_max_per_user: int = Field(default=200, ge=0, le=100_000)
    ai_security_topic_confirm_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    ai_security_topic_cache_ttl_seconds: int = Field(default=604_800, ge=60, le=2_592_000)
    # Time of all topic checks of one question together: question, context, and answer.
    ai_security_topic_answer_timeout_ms: int = Field(default=6000, ge=100, le=60_000)
    # An answer that could not be checked: ``withhold`` it, or ``allow`` it.
    ai_security_topic_unchecked_action: Literal["withhold", "allow"] = "withhold"
    # Topics of stored activity: events per batch, the time for one batch, and how long a
    # failed check is tried again before the event is left without topics.
    ai_security_topic_tag_batch_size: int = Field(default=50, ge=1, le=500)
    ai_security_topic_tag_budget_seconds: int = Field(default=60, ge=1, le=600)
    ai_security_topic_tag_retry_minutes: int = Field(default=60, ge=0, le=1440)

    # R19-07: time for the whole check of content before it leaves Rudix.
    ai_security_inline_timeout_ms: int = Field(default=3000, ge=100, le=30_000)
    # Check answers shown in Rudix too (redact or block), not only those that leave it.
    ai_security_guard_chat_answers: bool = False

    # R19-06: restricted documents that vector search leaves out up front (the check on the
    # result holds for all of them).
    ai_security_search_exclude_max: int = Field(default=2000, ge=0, le=10_000)
    ai_security_max_data_scan_policies: int = Field(default=50, ge=1, le=500)
    # Rescans: documents per task, the pause between two tasks, and how long a worker may
    # hold one document before another takes over.
    ai_security_rescan_batch_size: int = Field(default=20, ge=1, le=500)
    ai_security_rescan_pause_seconds: int = Field(default=5, ge=0, le=3600)
    ai_security_rescan_lease_seconds: int = Field(default=900, ge=60, le=86_400)
    ai_security_over_shared_interval_seconds: int = Field(default=3600, ge=60, le=86_400)
    ai_security_over_shared_max_documents: int = Field(default=100_000, ge=500, le=10_000_000)

    @model_validator(mode="after")
    def _topic_bands_in_order(self) -> AiContentSettings:
        if self.ai_security_topic_medium_similarity > self.ai_security_topic_high_similarity:
            raise ValueError(
                "AI_SECURITY_TOPIC_MEDIUM_SIMILARITY must not exceed "
                "AI_SECURITY_TOPIC_HIGH_SIMILARITY"
            )
        return self
