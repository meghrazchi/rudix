"""R12-04 review follow-ups: ``prompt_cache_key`` only for the platform OpenAI host, and the
split answer system template kept in step with the legacy answer template."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.openai.adapter import OpenAIChatProvider
from app.domains.ai.providers.openai.wire import OPENAI_FEATURES, openai_features_for
from app.domains.ai.providers.protocols import ChatCompletionRequest
from app.domains.chat.services.answer_prompt_layout import ANSWER_SYSTEM_TEMPLATE
from app.domains.prompt_templates.services.defaults import ANSWER_GENERATION_TEMPLATE

ANSWER = '{"answer": "a", "not_found": false, "citations": []}'


def _request() -> ChatCompletionRequest:
    return ChatCompletionRequest(prompt="user", system_message="static", prompt_cache_key="k")


class _Stream:
    def __init__(self) -> None:
        self._done = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self._done = True


def _client(calls: list[dict[str, Any]]) -> Any:
    completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=ANSWER))],
        model="gpt",
        usage=None,
    )

    async def create(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return _Stream() if kwargs.get("stream") else completion

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_cache_key_feature_is_only_for_the_platform_host() -> None:
    assert openai_features_for(None) is OPENAI_FEATURES
    assert openai_features_for("https://api.openai.com/v1").prompt_cache_key is True
    proxy = openai_features_for("https://gateway.example.com/openai/v1")
    assert proxy.prompt_cache_key is False
    # Everything else about the OpenAI wire is unchanged for a custom base URL.
    assert proxy.native_tools and proxy.json_schema_output and proxy.content_parts


async def test_adapter_on_a_custom_base_url_sends_no_cache_key() -> None:
    calls: list[dict[str, Any]] = []
    provider = OpenAIChatProvider(
        client=_client(calls),
        model_name="gpt",
        features=openai_features_for("https://gateway.example.com/v1"),
    )
    await provider.complete(_request())
    async for _chunk in provider.stream(_request()):
        pass  # pragma: no cover - the stream is empty
    assert len(calls) == 2
    assert all("prompt_cache_key" not in call for call in calls)


async def test_adapter_on_the_platform_sends_the_cache_key() -> None:
    calls: list[dict[str, Any]] = []
    provider = OpenAIChatProvider(client=_client(calls), model_name="gpt")
    await provider.complete(_request())
    async for _chunk in provider.stream(_request()):
        pass  # pragma: no cover - the stream is empty
    assert [call["prompt_cache_key"] for call in calls] == ["k", "k"]


def test_factory_drops_the_cache_key_for_an_org_base_url() -> None:
    factory = ProviderFactory()
    custom = factory._build_openai_chat_provider("sk-test", "https://gateway.example.com/v1")
    platform = factory._build_openai_chat_provider("sk-test")
    assert isinstance(custom, OpenAIChatProvider) and isinstance(platform, OpenAIChatProvider)
    assert custom._features.prompt_cache_key is False
    assert platform._features is OPENAI_FEATURES


def _static_part(template: str) -> str:
    """The rules and JSON schema, without the per-request variables."""
    end_marker = "If not_found is true, citations must be []."
    static = template[: template.index(end_marker) + len(end_marker)]
    for variable in (
        "{{ strategy_instruction }}",
        "{{ conflict_context }}",
        "{{ answer_language_instruction }}",
    ):
        static = static.replace(variable, "")
    return static


def test_split_system_template_matches_the_legacy_answer_template() -> None:
    """Rules 1-10 and the JSON schema are copied from ``ANSWER_GENERATION_TEMPLATE``; an edit
    to one (e.g. a schema change) must be made to both."""
    rule_11 = ANSWER_SYSTEM_TEMPLATE.index("11. ")
    rule_11_end = ANSWER_SYSTEM_TEMPLATE.index("\n", rule_11)
    without_rule_11 = ANSWER_SYSTEM_TEMPLATE[:rule_11] + ANSWER_SYSTEM_TEMPLATE[rule_11_end + 1 :]
    assert _static_part(without_rule_11) == _static_part(ANSWER_GENERATION_TEMPLATE)
    assert "advisory data" in ANSWER_SYSTEM_TEMPLATE[rule_11:rule_11_end]
