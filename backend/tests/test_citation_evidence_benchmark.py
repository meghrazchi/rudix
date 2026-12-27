"""The generated citation set keeps its result (drawing of pages is tested apart)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import citation_evidence_benchmark as benchmark


@pytest.mark.asyncio
async def test_generated_citations_point_at_the_right_page_and_passage() -> None:
    result = await benchmark.run(draw=False)
    total = result["tallies"]["all"]
    assert total["cases"] == 160
    assert total["file"] == total["page"] == total["passage"] == 160
    # Without a usable model citation, only files that support the answer are named.
    assert result["fallback"]["right_file_count"] >= 60
