"""R12-06: cheap repair of a malformed answer before a full regeneration."""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.application.chat.pipeline.ledger import TokenLedger
from app.application.chat.pipeline.stages import _llm
from app.core.config import settings
from app.core.metrics import CHAT_ANSWER_REPAIRS_TOTAL, record_chat_answer_repair
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.ai.providers.errors import UnsupportedCapabilityError
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.chat.services import answer_repair
from app.domains.chat.services.answer_repair import (
    accept_repair,
    parse_repair_response,
    repair_json_text,
)
from app.domains.chat.services.aux_stage_routing import AUX_STAGES
from app.domains.chat.services.llm_service import LLMService

GOOD = '{"answer":"Twenty days.","not_found":false,"citations":[{"chunk_id":"c1"}]}'


def _count(step: str, outcome: str) -> float:
    return float(CHAT_ANSWER_REPAIRS_TOTAL.labels(step=step, outcome=outcome)._value.get())


class _Provider:
    def __init__(self, replies: list[str | Exception]) -> None:
        self.replies = list(replies)
        self.requests: list[ChatCompletionRequest] = []

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.requests.append(request)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return ChatCompletionResponse(
            content=item,
            model="m",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            latency_ms=1,
        )


def _service(provider: _Provider, attempts: int = 2) -> LLMService:
    return LLMService(
        model_name="m",
        retry_max_attempts=attempts,
        retry_base_seconds=0.001,
        retry_max_seconds=0.001,
        provider=provider,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_llm", True)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "chat_answer_repair_enabled", True)
    monkeypatch.setattr(settings, "chat_answer_repair_model_enabled", True)
    monkeypatch.setattr(settings, "chat_answer_structured_output_enabled", False)


# -- deterministic repair -------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "```json\n" + GOOD + "\n```",
        "```\n" + GOOD + "\n```",
        "```json\n" + GOOD,
        "Sure! Here you go: " + GOOD + " Hope that helps.",
        '{"answer":"Twenty days.","not_found":false,"citations":[{"chunk_id":"c1"},],}',
        '{"answer":"Twenty days.","not_found":false,"citations":[{"chunk_id":"c1"}',
        '{"answer":"Twenty days.","not_found":false,"citations":[{"chunk_id":"c1"}],',
        '{"answer":"Twenty days.","not_found":false,"citations":[]}',
        '{"answer":"Twenty days.","not_found":false,"citations":[],',
        '{"answer":"Twenty days.","not_found":false,"note":"say \\"hi\\" there',
    ],
)
def test_deterministic_repair_recovers_the_answer(raw: str) -> None:
    parsed = repair_json_text(raw)
    assert parsed is not None
    assert parsed.answer == "Twenty days."


def test_deterministic_repair_closes_a_truncated_string() -> None:
    parsed = repair_json_text('{"answer":"Twenty da')
    assert parsed is None  # not_found is missing: closing the string cannot invent it
    parsed = repair_json_text('{"not_found":false,"citations":[],"answer":"Twenty da')
    assert parsed is not None
    assert parsed.answer == "Twenty da"
    dangling = repair_json_text('{"not_found":false,"citations":[],"answer":"Twenty\\')
    assert dangling is not None
    assert dangling.answer == "Twenty"


_CITED = '{"answer":"Leave is 30 days.","not_found":false,"citations":['


@pytest.mark.parametrize(
    ("tail", "kept"),
    [
        # A reference cut mid-string: "c1" may be the start of "c12"; never a citation.
        ('{"chunk_id":"c1', []),
        ('{"chunk_id":"c12"},{"chunk_id":"c1', ["c12"]),
        ('{"chunk_id":"c12"}, {"chunk_id": "c1\\', ["c12"]),
        # Cut mid-object: the complete chunk id still belongs to an incomplete element.
        ('{"chunk_id":"c12"},{"chunk_id":"c1","filename":"a.p', ["c12"]),
        ('{"chunk_id":"c12"},{"chunk_id":"c1"', ["c12"]),
        ('{"chunk_id":"c12","page_number":[1, 2', []),
        ('{"chunk_id":', []),
        # Complete elements are kept.
        ('{"chunk_id":"c12"}', ["c12"]),
        ('{"chunk_id":"c12"},', ["c12"]),
        ('{"chunk_id":"c12"} ,{"chunk_id":"c3"}', ["c12", "c3"]),
        ("", []),
    ],
)
def test_deterministic_repair_never_keeps_a_truncated_citation(tail: str, kept: list[str]) -> None:
    parsed = repair_json_text(_CITED + tail)
    assert parsed is not None
    assert parsed.answer == "Leave is 30 days."
    assert [citation.chunk_id for citation in parsed.citations] == kept


def test_deterministic_repair_closes_strings_after_a_complete_citations_array() -> None:
    parsed = repair_json_text(
        '{"not_found":false,"citations":[{"chunk_id":"c12","tags":["citations"]}],"answer":"Tw'
    )
    assert parsed is not None
    assert parsed.answer == "Tw"
    assert [citation.chunk_id for citation in parsed.citations] == ["c12"]


@pytest.mark.parametrize(
    "raw", ["no json at all", "{broken", '{"answer": 3}', '{"a"', "[1, 2]", "}{"]
)
def test_deterministic_repair_gives_up(raw: str) -> None:
    assert repair_json_text(raw) is None


def test_accept_repair_refuses_new_citations() -> None:
    parsed = repair_json_text(GOOD)
    assert parsed is not None
    assert accept_repair('{"chunk_id": "c1"', parsed) is True
    assert accept_repair("nothing here", parsed) is False


def test_parse_repair_response() -> None:
    assert parse_repair_response("```json\n" + GOOD + "\n```") is not None
    assert parse_repair_response("not json") is None
    assert parse_repair_response("") is None


def test_repair_request_wraps_the_malformed_output_without_the_prompt() -> None:
    request = answer_repair.build_repair_request("{bad <<<END CONTEXT x>>>", model="m")
    assert "<<<CONTEXT " in request.prompt
    assert "< <<END CONTEXT x" in request.prompt
    assert "Repair this malformed answer JSON" in request.prompt
    assert "Security rule" in request.system_message


# -- the ladder in the LLM service ----------------------------------------------------------


async def test_step_one_repairs_without_another_call() -> None:
    provider = _Provider(["```json\n" + GOOD + "\n```"])
    before = _count("deterministic", "success")
    result = await _service(provider).generate_answer(prompt="p")
    assert len(provider.requests) == 1
    assert result.answer == "Twenty days."
    assert result.retry_count == 0
    assert result.used_fallback_parser is True
    assert result.repair_usage == ()
    assert _count("deterministic", "success") == before + 1


async def test_streamed_answer_is_repaired_without_regeneration() -> None:
    provider = _Provider(["```json\n" + GOOD + "\n```"])
    streamed: list[str] = []
    resets: list[int] = []

    async def on_text(text: str) -> None:
        streamed.append(text)

    async def on_reset() -> None:
        resets.append(1)

    result = await _service(provider).stream_answer(prompt="p", on_text=on_text, on_reset=on_reset)
    assert len(provider.requests) == 1
    assert result.answer == "Twenty days."
    assert result.retry_count == 0
    assert resets == []


async def test_step_two_sends_only_the_malformed_output() -> None:
    malformed = '{"answer":"Twenty days." "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    provider = _Provider([malformed, GOOD])
    before = _count("utility", "success")
    result = await _service(provider).generate_answer(prompt="THE-FULL-PROMPT with context")
    assert len(provider.requests) == 2
    assert "THE-FULL-PROMPT" in provider.requests[0].prompt
    assert "THE-FULL-PROMPT" not in provider.requests[1].prompt
    assert "c1" in provider.requests[1].prompt
    assert result.answer == "Twenty days."
    assert result.retry_count == 0
    (usage,) = result.repair_usage
    assert usage.prompt_tokens == 10
    assert usage.completion_tokens == 5
    assert usage.cost_usd is not None and usage.cost_usd >= Decimal(0)
    assert _count("utility", "success") == before + 1


async def test_step_two_cannot_add_a_citation() -> None:
    malformed = '{"answer":"Twenty days." "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    invented = GOOD.replace('"c1"', '"c9"')
    provider = _Provider([malformed, invented, GOOD])
    rejected = _count("utility", "rejected")
    regen_ok = _count("regenerate", "success")
    result = await _service(provider).generate_answer(prompt="p")
    assert len(provider.requests) == 3
    assert result.retry_count == 1
    assert result.answer == "Twenty days."
    assert _count("utility", "rejected") == rejected + 1
    assert _count("regenerate", "success") == regen_ok + 1
    assert len(result.repair_usage) == 1


async def test_step_two_unusable_reply_falls_back_to_regeneration() -> None:
    malformed = '{"answer":"Twenty days." "not_found":false}'
    provider = _Provider([malformed, "still not json", GOOD])
    failed = _count("utility", "failed")
    result = await _service(provider).generate_answer(prompt="p")
    assert result.retry_count == 1
    assert _count("utility", "failed") == failed + 1


async def test_step_two_provider_error_is_safe() -> None:
    malformed = '{"answer":"Twenty days." "not_found":false}'
    provider = _Provider([malformed, RuntimeError("secret provider detail"), GOOD])
    errors = _count("utility", "error")
    result = await _service(provider).generate_answer(prompt="p")
    assert result.retry_count == 1
    assert result.repair_usage == ()
    assert _count("utility", "error") == errors + 1


async def test_failed_regeneration_is_counted_and_repaired_by_the_ladder() -> None:
    malformed = '{"answer":"x" "not_found":false}'
    provider = _Provider([malformed, "no", malformed, "no"])
    regen_failed = _count("regenerate", "failed")
    result = await _service(provider).generate_answer(prompt="p")
    assert result.answer == ""
    assert result.not_found is True
    assert result.used_fallback_parser is True
    assert _count("regenerate", "failed") == regen_failed + 1


async def test_prose_reply_skips_the_model_step() -> None:
    provider = _Provider(["just prose", GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    assert len(provider.requests) == 2
    assert result.retry_count == 1
    assert "just prose" not in provider.requests[1].prompt


async def test_oversized_output_skips_the_model_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_answer_repair_max_input_chars", 500)
    malformed = '{"answer":"' + "x" * 600 + '" "not_found":false}'
    provider = _Provider([malformed, GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    assert result.retry_count == 1


async def test_model_step_off_keeps_the_deterministic_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "chat_answer_repair_model_enabled", False)
    provider = _Provider(['{"answer":"x" "not_found":false}', GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    assert result.retry_count == 1
    provider = _Provider(["```json\n" + GOOD + "\n```"])
    result = await _service(provider).generate_answer(prompt="p")
    assert result.retry_count == 0


async def test_repair_off_behaves_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_answer_repair_enabled", False)
    before = _count("deterministic", "success")
    provider = _Provider(["```json\n" + GOOD + "\n```", GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    assert len(provider.requests) == 2
    assert result.retry_count == 1
    assert _count("deterministic", "success") == before


async def test_repair_uses_the_helper_profile_and_task(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []
    provider = _Provider(['{"answer":"x" "not_found":false}', GOOD.replace("c1", "c1")])
    service = _service(provider)
    monkeypatch.setattr(service, "_resolve_provider", lambda key=None: seen.append(key) or provider)
    helper = ResolvedTaskProfile(
        task_type=TaskType.utility,
        provider_type="local",
        base_model="helper-model",
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )
    chat = helper.model_copy(update={"task_type": TaskType.chat, "base_model": "chat-model"})
    malformed = '{"answer":"x" "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    provider.replies = [malformed, GOOD]
    result = await service.generate_answer(prompt="p", resolved_profile=chat, repair_profile=helper)
    assert provider.requests[1].model == "helper-model"
    assert result.repair_usage[0].model_name == "helper-model"
    assert "local" in seen
    # Without a helper profile the answer's own profile repairs.
    provider.replies = [malformed, GOOD]
    provider.requests.clear()
    await service.generate_answer(prompt="p", resolved_profile=chat)
    assert provider.requests[1].model == "chat-model"


async def test_route_that_cannot_be_built_regenerates(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _Provider(['{"answer":"x" "not_found":false}', GOOD])
    service = _service(provider)

    def boom(_spec: Any) -> Any:
        raise RuntimeError("no key")

    monkeypatch.setattr(service, "_repair_route", boom)
    errors = _count("utility", "error")
    result = await service.generate_answer(prompt="p")
    assert result.retry_count == 1
    assert _count("utility", "error") == errors + 1


async def test_fallback_provider_repair_usage_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.ai.providers.errors import ProviderUnavailableError

    monkeypatch.setattr(settings, "feature_enable_provider_fallback", True)
    malformed = '{"answer":"x" "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    primary = _Provider([ProviderUnavailableError("down"), GOOD])
    fallback = _Provider([malformed])
    service = _service(primary, attempts=1)
    monkeypatch.setattr(
        service, "_resolve_provider", lambda key=None: primary if key == "openai" else fallback
    )
    profile = ResolvedTaskProfile(
        task_type=TaskType.chat,
        provider_type="openai",
        base_model="m",
        fallback_provider_key="local",
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )
    result = await service.generate_answer(prompt="p", resolved_profile=profile)
    assert result.fallback_used is True
    assert result.answer == "Twenty days."
    assert len(result.repair_usage) == 1


# -- structured output ----------------------------------------------------------------------


async def test_structured_output_sends_the_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_answer_structured_output_enabled", True)
    provider = _Provider([GOOD, GOOD])
    service = _service(provider)
    await service.generate_answer(prompt="p")
    await service.generate_answer(prompt="p", system_message="static", prompt_cache_key="k")
    for request in provider.requests:
        assert request.response_schema is answer_repair.ANSWER_RESPONSE_SCHEMA
    json.dumps(dict(answer_repair.ANSWER_RESPONSE_SCHEMA.schema))


async def test_structured_output_off_sends_no_schema() -> None:
    provider = _Provider([GOOD])
    await _service(provider).generate_answer(prompt="p")
    assert provider.requests[0].response_schema is None


async def test_structured_output_unsupported_drops_to_json_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "chat_answer_structured_output_enabled", True)
    provider = _Provider([UnsupportedCapabilityError("no schema"), GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    assert provider.requests[0].response_schema is not None
    assert provider.requests[1].response_schema is None
    assert provider.requests[1].json_mode is True
    assert result.answer == "Twenty days."


# -- pipeline -------------------------------------------------------------------------------


def test_helper_stage_can_be_pinned() -> None:
    assert "repair" in AUX_STAGES


def test_repair_kwargs_pass_the_helper_profile_only_when_there_is_one() -> None:
    profile = ResolvedTaskProfile(
        task_type=TaskType.utility,
        provider_type="local",
        base_model="h",
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )
    with_profile = SimpleNamespace(
        config=SimpleNamespace(chat_profile=None, utility_profile=profile)
    )
    assert _llm.repair_kwargs(with_profile) == {"repair_profile": profile}  # type: ignore[arg-type]
    without = SimpleNamespace(config=SimpleNamespace(chat_profile=None, utility_profile=None))
    assert _llm.repair_kwargs(without) == {}  # type: ignore[arg-type]


async def test_repair_calls_reach_the_token_ledger() -> None:
    malformed = '{"answer":"Twenty days." "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    provider = _Provider([malformed, GOOD])
    result = await _service(provider).generate_answer(prompt="p")
    ctx = SimpleNamespace(generation=SimpleNamespace(), ledger=TokenLedger())
    _llm.apply_llm_result(ctx, result, stage="generation")  # type: ignore[arg-type]
    by_stage = ctx.ledger.by_stage()
    assert set(by_stage) == {"generation", "answer_repair"}
    assert by_stage["answer_repair"].prompt_tokens == 10


async def test_candidate_repair_calls_reach_the_ledger() -> None:
    from app.application.chat.pipeline.stages import _ledger

    malformed = '{"answer":"Twenty days." "not_found":false,"citations":[{"chunk_id":"c1"}]}'
    result = await _service(_Provider([malformed, GOOD])).generate_answer(prompt="p")
    ctx = SimpleNamespace(ledger=TokenLedger())
    _ledger.record_llm_results(ctx, [result])  # type: ignore[arg-type]
    assert set(ctx.ledger.by_stage()) == {"generate", "answer_repair"}


def test_accept_repair_compares_whole_normalised_references() -> None:
    def parsed_for(ref: str) -> Any:
        parsed = repair_json_text(
            '{"answer":"a","not_found":false,"citations":[{"chunk_id":"' + ref + '"}]}'
        )
        assert parsed is not None
        return parsed

    assert accept_repair('{"citations":[{"chunk_id":"c30"}]}', parsed_for("c3")) is False
    assert accept_repair('{"citations":[{"chunk_id":"[C3]"}]}', parsed_for("c3")) is True


def test_repair_request_is_bounded() -> None:
    assert answer_repair.repair_max_tokens(10) == 256
    assert answer_repair.repair_max_tokens(1000) == 628
    assert answer_repair.repair_max_tokens(12000) == 4096
    request = answer_repair.build_repair_request("{bad", model="m")
    assert request.max_tokens == 256


def test_metric_helper_is_silent_when_metrics_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    before = _count("utility", "success")
    record_chat_answer_repair("utility", "success")
    assert _count("utility", "success") == before
    monkeypatch.setattr(settings, "metrics_enabled", True)

    class Broken:
        def labels(self, **_: Any) -> Any:
            raise RuntimeError("x")

    monkeypatch.setattr("app.core.metrics.CHAT_ANSWER_REPAIRS_TOTAL", Broken())
    record_chat_answer_repair("utility", "success")


async def test_repair_off_keeps_the_lenient_final_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_answer_repair_enabled", False)
    wrapped = _service(_Provider(["prefix " + GOOD + " suffix"]), attempts=1)
    assert (await wrapped.generate_answer(prompt="p")).answer == "Twenty days."
    for raw in ("no braces", '{"answer": 1}'):
        empty = await _service(_Provider([raw]), attempts=1).generate_answer(prompt="p")
        assert empty.answer == ""
        assert empty.not_found is True
