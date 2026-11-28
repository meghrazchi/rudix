"""``FEATURE_ENABLE_CHUNKING_PROFILES`` does not change ingestion without an org profile (R09-08).

Evidence for flipping the default to ``true`` in 0.9.0: every ingestion golden scenario,
none of which has an organisation chunking profile, renders byte-identical chunks, vector
payloads, and metadata with the flag off and on. The flag gates the chunking-profile admin
API only; ingestion uses a profile only when a reindex request names one.
"""

from __future__ import annotations

import json

import pytest
from ingestion_golden_support import (
    GOLDEN_DIR,
    IngestionEnv,
    ingestion_env,  # noqa: F401  (fixture)
    snapshot,
)
from test_ingestion_golden import SCENARIOS

from app.core.config import settings


@pytest.mark.parametrize("flag", [False, True])
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_ingestion_is_byte_identical_with_the_flag_on_and_off(
    ingestion_env: IngestionEnv,  # noqa: F811
    name: str,
    flag: bool,
) -> None:
    ingestion_env.monkeypatch.setattr(settings, "feature_enable_chunking_profiles", flag)
    seeded, outcome = SCENARIOS[name](ingestion_env)
    rendered = (
        json.dumps(
            snapshot(ingestion_env, seeded, outcome=outcome),
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n"
    )
    # The fixtures were recorded with the flag off (its default before 0.9.0).
    assert rendered == (GOLDEN_DIR / f"{name}.json").read_text(encoding="utf-8")
