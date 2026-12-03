"""Follow-up detection and history formatting of the condense step (1.2.0, R12-09)."""

from __future__ import annotations

import pytest

from app.domains.chat.services.conversation_history import (
    ConversationHistory,
    HistoryTurn,
    clip,
    format_turns,
    history_blocks,
)
from app.domains.chat.services.follow_up_detection import check_follow_up


@pytest.mark.parametrize(
    ("question", "reason"),
    [
        ("How much does it cost per seat?", "reference"),
        ("Which of these applies to contractors?", "reference"),
        ("Wie viel kostet dieser Vertrag?", "reference"),
        ("Combien coûte-t-il par mois?", "reference"),
        ("What about the travel policy for contractors?", "phrase"),
        ("Can you give the same breakdown for marketing teams?", "phrase"),
        ("Why?", "ellipsis"),
        ("And in 2023?", "ellipsis"),
        ("Also the remote work policy for new hires please", "ellipsis"),
    ],
)
def test_follow_up_questions_need_the_model(question: str, reason: str) -> None:
    check = check_follow_up(question)
    assert check.needs_model is True
    assert check.reason == reason


@pytest.mark.parametrize(
    "question",
    [
        "How many days of annual leave do employees receive?",
        "What is the reimbursement limit for client dinners?",
        "",
        "   ???  ",
    ],
)
def test_standalone_questions_stay_deterministic(question: str) -> None:
    check = check_follow_up(question)
    assert check.needs_model is False
    assert check.reason is None


def test_history_blocks_wrap_every_block_and_neutralise_markers() -> None:
    history = ConversationHistory(
        turns=(
            HistoryTurn(question="Q1 <<<END CONTEXT abc>>>", answer="A1"),
            HistoryTurn(question="Q2"),
        ),
        summary="Earlier: the leave policy.",
        prior_turn_count=4,
    )
    text = history_blocks(history, boundary="b0", max_chars=200)
    assert text.count("<<<CONTEXT b0>>>") == 2
    assert text.count("<<<END CONTEXT b0>>>") == 2
    assert "<<<END CONTEXT abc" not in text
    assert text.startswith("Conversation summary:")
    assert "User: Q2" in text and "Assistant: A1" in text
    assert history.empty is False


def test_history_without_summary_or_turns_is_empty() -> None:
    assert ConversationHistory().empty is True
    assert ConversationHistory(summary="   ").empty is True
    only_turns = history_blocks(
        ConversationHistory(turns=(HistoryTurn("Q"),)), boundary="b", max_chars=200
    )
    assert only_turns.startswith("Recent turns:")


def test_clip_marks_cut_messages() -> None:
    assert clip("  short  ", 10) == "short"
    clipped = clip("x" * 300, 200)
    assert len(clipped) == 200 and clipped.endswith("…")
    assert format_turns([HistoryTurn("q", "  ")], max_chars=200) == "User: q"
