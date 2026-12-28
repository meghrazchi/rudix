"""``LLMService`` takes the source markers out: streamed, final, retried, and cut answers."""

from __future__ import annotations

import json

import pytest
from test_llm_stream_answer import (
    _answer,
    _CompleteOnly,
    _FailAfter,
    _no_sleep,
    _Recorder,
    _ScriptedStreamProvider,
)

from app.domains.ai.providers.errors import ProviderTimeoutError
from app.domains.chat.services import llm_service
from app.domains.chat.services.llm_service import LLMService
from app.domains.chat.services.source_markers import MarkerSpec

pytestmark = [pytest.mark.asyncio]
SPEC = MarkerSpec("c", 3)
RAW = "Eins 🚀.[[c1]] Zwei.[[c2]][[c3]]\n\n- دو.[[c1]]"
CLEAN = "Eins 🚀. Zwei.\n\n- دو."


async def test_stream_and_final_text_are_equal_and_clean() -> None:
    recorder = _Recorder()
    result = await LLMService(provider=_ScriptedStreamProvider([_answer(RAW)])).stream_answer(
        prompt="Q?", on_text=recorder.on_text, on_reset=recorder.on_reset, source_markers=SPEC
    )
    assert recorder.text() == result.answer == CLEAN
    assert not any("[" in value or not value for _, value in recorder.events)
    assert result.source_marks is not None
    assert [mark.numbers for mark in result.source_marks] == [(1,), (2,), (3,), (1,)]


async def test_a_held_back_end_is_sent() -> None:
    recorder = _Recorder()
    await LLMService(provider=_ScriptedStreamProvider([_answer("See [1")])).stream_answer(
        prompt="Q?", on_text=recorder.on_text, source_markers=SPEC
    )
    assert recorder.text() == "See [1"


async def test_a_retry_starts_with_a_new_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_service.asyncio, "sleep", _no_sleep)
    cut = _FailAfter(_answer("Half.[[c1]] and [[c")[:36], ProviderTimeoutError("slow"))
    recorder = _Recorder()
    service = LLMService(provider=_ScriptedStreamProvider([cut, _answer(RAW)]))
    result = await service.stream_answer(
        prompt="Q?", on_text=recorder.on_text, on_reset=recorder.on_reset, source_markers=SPEC
    )
    assert recorder.resets() == ["retry"]
    assert recorder.text().endswith(CLEAN) and "[" not in recorder.text()
    assert result.answer == CLEAN


async def test_the_length_limit_counts_the_clean_text() -> None:
    service = LLMService(provider=_CompleteOnly(_answer("Abc.[[c1]] Def.[[c2]] Ghi.[[c3]]")))
    service.max_answer_chars = 9
    result = await service.generate_answer(prompt="Q?", source_markers=SPEC)
    assert result.answer == "Abc. Def."
    assert result.source_marks is not None
    assert [mark.numbers for mark in result.source_marks] == [(1,), (2,)]


async def test_an_answer_of_markers_only_is_no_answer() -> None:
    result = await LLMService(provider=_CompleteOnly(_answer("[[c1]]"))).generate_answer(
        prompt="Q?", source_markers=SPEC
    )
    assert (result.answer, result.not_found) == ("", True)


async def test_output_cut_in_a_marker_is_repaired() -> None:
    raw = json.dumps({"answer": "One.[[c1]] Two.[[c2]]"})[:-5]
    result = await LLMService(provider=_CompleteOnly(raw)).generate_answer(
        prompt="Q?", source_markers=SPEC
    )
    assert "[" not in result.answer


async def test_without_markers_nothing_changes() -> None:
    result = await LLMService(provider=_CompleteOnly(_answer(RAW))).generate_answer(prompt="Q?")
    assert result.answer == RAW and result.source_marks is None
