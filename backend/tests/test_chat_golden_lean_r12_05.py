"""Golden transcripts of the lean answer prompt (R12-05).

With ``CHAT_LEAN_PROMPT_ENABLED`` the model sees one header line per context block and cites
short references (``c1``); the server joins the real citation back and fills the snippet from
the cited chunk. The response shape is that of the legacy goldens.
"""

from __future__ import annotations

import json
import re

import pytest
from chat_golden_support import (
    GoldenWorld,
    SeedDoc,
    assert_matches_golden,
    golden_target,
    seed_documents,
)
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_golden_transcripts import (
    HIGH_RISK_QUESTION,
    RUNS,
    TEXT_A,
    TEXT_B,
    ScenarioSpec,
    run_golden,
)
from test_chat_query_api import chat_query_client  # noqa: F401  (pytest fixture re-export)

from app.core.config import settings
from app.models.enums import OrganizationRole

pytestmark = [pytest.mark.asyncio]

MEMBER = OrganizationRole.member
_HEADER_RE = re.compile(r"^\[(c\d+)\] ")


def lean_blocks(prompt: str) -> list[tuple[str, str]]:
    """``(reference, first text line)`` of each lean context block."""
    lines = prompt.splitlines()
    blocks: list[tuple[str, str]] = []
    for index, line in enumerate(lines[:-1]):
        match = _HEADER_RE.match(line)
        if match:
            blocks.append((match.group(1), lines[index + 1].strip()))
    return blocks


def _cite_first_reference(prompt: str) -> str:
    """Cite the first block by reference, with an invented snippet the server must drop."""
    blocks = lean_blocks(prompt)
    if not blocks:
        return json.dumps({"answer": "", "not_found": True, "citations": []})
    ref, text = blocks[0]
    return json.dumps(
        {
            "answer": text,
            "not_found": False,
            "citations": [{"chunk_id": ref, "text_snippet": "An invented quotation."}],
        }
    )


def _cite_unknown_reference(_prompt: str) -> str:
    return json.dumps({"answer": TEXT_A, "not_found": False, "citations": [{"chunk_id": "c9"}]})


def _lean(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(settings, "chat_lean_prompt_enabled", True)


async def _grounded(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    _lean(mp)
    await seed_documents(db, world, [SeedDoc("a", TEXT_A, 0.92), SeedDoc("b", TEXT_B, 0.88)])


async def _unknown(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    _lean(mp)
    await seed_documents(db, world, [SeedDoc("a", TEXT_A, 0.92)])


async def _tree_search(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    _lean(mp)
    mp.setattr(settings, "feature_enable_planner_critic_refiner", True)
    mp.setattr(settings, "feature_enable_tree_search_reasoning", True)
    await seed_documents(db, world, [SeedDoc("a", TEXT_A, 0.92), SeedDoc("b", TEXT_B, 0.88)])
    world.payload["question"] = HIGH_RISK_QUESTION


SCENARIOS: dict[str, ScenarioSpec] = {
    "lean_grounded": (_grounded, MEMBER, {"answer": _cite_first_reference}, frozenset()),
    "lean_unknown_reference": (
        _unknown,
        MEMBER,
        {"answer": _cite_unknown_reference},
        frozenset(),
    ),
    "lean_tree_search": (
        _tree_search,
        MEMBER,
        {"tree_search": _cite_first_reference},
        frozenset(),
    ),
}


def test_lean_blocks_parses_headers() -> None:
    prompt = "[c1] a.pdf p.2\nFirst.\nmore\n[c2] b.pdf\nSecond.\n[c3] trailing"
    assert lean_blocks(prompt) == [("c1", "First."), ("c2", "Second.")]
    assert json.loads(_cite_first_reference("no blocks"))["not_found"] is True


@pytest.mark.parametrize("transport", RUNS)
@pytest.mark.parametrize("scenario", list(SCENARIOS))
async def test_chat_golden_lean_transcript(
    scenario: str,
    transport: str,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcript = await run_golden(
        SCENARIOS[scenario],
        transport,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    fixture_transport, allow_update = golden_target(transport)
    assert_matches_golden(scenario, fixture_transport, transcript, allow_update=allow_update)
