"""Offline token accounting (docs/roadmap/TOKEN_EFFICIENCY_PLAN.md).

Fake model providers count the tokens the real chat pipeline, agent loop, and graph
extraction send and receive for a fixed set of questions and synthetic documents. No model
is called: the answers are canned, so the figures say how many tokens a plan costs and
nothing about the quality of its answers.

What is counted (``cl100k_base``; another model's tokenizer gives other absolute numbers):

- ``input_tokens``: tool specifications, response schema, system message, and messages;
- ``output_tokens``: the canned output, cut at the request's ``max_tokens`` as a provider
  cuts it;
- ``breakpoint_tokens``: the longest prefix up to a cache breakpoint (``CacheHint``) that an
  earlier request marked too: what a provider with explicit caching (Anthropic) can reuse;
- ``cacheable_tokens``: the longest prefix an earlier request of the same plan already sent,
  when it reaches ``MIN_CACHEABLE_TOKENS`` (the smallest prefix OpenAI caches). An upper
  bound: a real cache also needs the entry to be alive;
- ``cache_write_tokens``: the marked prefix that no earlier request marked: what a provider
  with explicit caching bills as a cache write. ``unread_write_tokens`` is the part written by
  the last agent call, which nothing reads;
- ``repeated_tokens``: the same longest prefix without the minimum: how far a stage is from
  being cacheable at all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest
import tiktoken
from chat_golden_providers import DEFAULT_RESPONDERS

from app.core import token_profile
from app.core.config import settings
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse

DISCLAIMER = (
    "Offline token counts with canned model answers (cl100k_base). They measure tokens and "
    "calls, not answer quality."
)
MIN_CACHEABLE_TOKENS = 1024
FIXTURE_DIR = Path(__file__).parent / "fixtures" / "token_accounting"


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def encode(text: str) -> list[int]:
    return _encoding().encode(text, disallowed_special=())


_BOUNDARY_RE = re.compile(r"CONTEXT ([0-9a-f]{16})>>>")
# Thirteen tokens inside its marker line: the mean over random boundaries.
_FIXED_BOUNDARY = "9b74c9897bac770f"


def billed_tokens(text: str) -> int:
    """Token count of ``text`` with the random context boundary at a fixed value: the same
    prompt always counts the same. Prefixes are compared on the real text."""
    for boundary in set(_BOUNDARY_RE.findall(text)):
        text = text.replace(boundary, _FIXED_BOUNDARY)
    return len(encode(text))


def wire_text(request: ChatCompletionRequest) -> str:
    """Everything of the request that is billed as input, in the order providers read it."""
    parts = [
        json.dumps([tool.name, tool.description, tool.parameters], default=str)
        for tool in request.tools
    ]
    if request.response_schema is not None:
        parts.append(json.dumps(request.response_schema.schema, default=str))
    parts.append(request.system_message)
    if request.messages:
        for message in request.messages:
            parts.append(f"{message.role}\n{message.text}")
            parts.extend(f"{call.name}{call.arguments}" for call in message.tool_calls)
    else:
        parts.append(request.prompt)
    return "\n".join(parts)


def marked_prefixes(request: ChatCompletionRequest) -> list[str]:
    """The wire text up to each cache breakpoint of the request."""
    prefixes = []
    for hint in request.cache_hints:
        if hint.target == "message":
            messages = request.messages[: (hint.message_index or 0) + 1]
            prefixes.append(wire_text(replace(request, messages=messages, cache_hints=[])))
        elif hint.target == "system":
            static = replace(request, messages=[], prompt="", cache_hints=[])
            prefixes.append(wire_text(static).rstrip("\n"))
    return prefixes


def request_kind(request: ChatCompletionRequest) -> str:
    """The stage of a chat request, from its prompt or (cache layout) system message."""
    text = f"{request.system_message}\n{request.prompt}"
    markers = (
        ("You are reranking retrieved document chunks", "rerank"),
        ("You are a search-query optimizer", "rewrite"),
        ("You are a source-conflict analyst", "conflict"),
        ("You are a grounded-answer fact-checker", "verifier"),
        ("You are an answer refiner", "refiner"),
        ("named-entity extraction engine", "graph_entities"),
        ("relationship extraction engine", "graph_relations"),
        ("entities and the relationships between them", "graph_combined"),
    )
    for marker, kind in markers:
        if marker in text:
            return kind
    return "agent" if request.tools else "answer"


@dataclass
class StageTokens:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cacheable_tokens: int = 0
    breakpoint_tokens: int = 0
    cache_write_tokens: int = 0
    repeated_tokens: int = 0
    truncated_outputs: int = 0

    def add(self, other: StageTokens) -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))

    def as_dict(self) -> dict[str, int]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


def _common_prefix(left: list[int], right: list[int]) -> int:
    count = 0
    for a, b in zip(left, right, strict=False):
        if a != b:
            break
        count += 1
    return count


Responder = Callable[[str, ChatCompletionRequest], str]


@dataclass
class CountingProvider:
    """Answers with ``respond(kind, request)`` and counts every request by stage."""

    respond: Responder
    stages: dict[str, StageTokens] = field(default_factory=dict)
    requests: list[ChatCompletionRequest] = field(default_factory=list)
    last_agent_write: int = 0
    _marked: set[str] = field(default_factory=set)
    _seen: list[list[int]] = field(default_factory=list)

    def factory(self, *_: object) -> CountingProvider:
        return self

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        kind = request_kind(request)
        text = wire_text(request)
        tokens = encode(text)
        billed = billed_tokens(text)
        content = self.respond(kind, request)
        output = encode(content)
        truncated = request.max_tokens is not None and len(output) > request.max_tokens
        if truncated:
            output = output[: request.max_tokens]
            content = _encoding().decode(output)
        shared = max((_common_prefix(tokens, earlier) for earlier in self._seen), default=0)
        cacheable = shared if shared >= MIN_CACHEABLE_TOKENS else 0
        reused = max((len(encode(p)) for p in self._marked if text.startswith(p)), default=0)
        breakpoints = reused if reused >= MIN_CACHEABLE_TOKENS else 0
        marked = marked_prefixes(request)
        longest = max((len(encode(prefix)) for prefix in marked), default=0)
        written = max(0, longest - breakpoints) if longest >= MIN_CACHEABLE_TOKENS else 0
        if kind == "agent":
            self.last_agent_write = written
        self._marked.update(marked)
        self._seen.append(tokens)
        self.requests.append(request)
        self.stages.setdefault(kind, StageTokens()).add(
            StageTokens(
                1, billed, len(output), cacheable, breakpoints, written, shared, int(truncated)
            )
        )
        return ChatCompletionResponse(
            content=content,
            model=request.model or settings.openai_llm_model,
            prompt_tokens=billed,
            completion_tokens=len(output),
            total_tokens=billed + len(output),
            latency_ms=1,
            stop_reason="max_tokens" if truncated else "end_turn",
        )

    def report(self) -> dict[str, Any]:
        total = StageTokens()
        for stage in self.stages.values():
            total.add(stage)
        return {
            "total": {**total.as_dict(), "unread_write_tokens": self.last_agent_write},
            "stages": {name: self.stages[name].as_dict() for name in sorted(self.stages)},
        }


def chat_responder(kind: str, request: ChatCompletionRequest) -> str:
    return DEFAULT_RESPONDERS[kind](f"{request.system_message}\n{request.prompt}")


# About 1000 tokens in 40 claims, below the 4000 characters the verifier reads.
LONG_ANSWER = " ".join(
    f"Rule {i} gives each employee {i + 10} days, and the travel desk records request {i}."
    for i in range(1, 41)
)


def long_answer_responder(kind: str, request: ChatCompletionRequest) -> str:
    """``LONG_ANSWER``, and a verifier that copies it and lists each of its 40 claims."""
    payload = json.loads(chat_responder(kind, request))
    if kind == "answer":
        payload["answer"] = LONG_ANSWER
    elif kind == "verifier":
        claims = [f"{claim}." for claim in LONG_ANSWER.rstrip(".").split(". ")]
        payload |= {
            "revised_answer": LONG_ANSWER,
            "claim_count": len(claims),
            "supported_claim_count": len(claims),
            "claims": [
                {
                    "claim_text": claim,
                    "support_status": "supported",
                    "citation_indices": [{"citation_index": 1}],
                }
                for claim in claims
            ],
        }
    return json.dumps(payload)


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    name: str
    settings: dict[str, Any] = field(default_factory=dict)


# Every optional helper stage on: what an organization that turned them on pays.
ALL_STAGES: dict[str, Any] = {
    "feature_enable_query_rewriting": True,
    "feature_enable_grounded_answer_verification": True,
    "feature_enable_conflict_detection": True,
}


@contextmanager
def plan_settings(monkeypatch: pytest.MonkeyPatch, plan: Plan) -> Iterator[None]:
    """The plan's settings, on a deployment that sets no token switch explicitly. The random
    verifier sample is off: the figures must not depend on a message ID."""
    with monkeypatch.context() as patch:
        patch.setattr(token_profile, "explicit_settings", lambda: frozenset())
        patch.setattr(settings, "chat_adaptive_verifier_sample_rate", 0.0)
        for name, value in plan.settings.items():
            patch.setattr(settings, name, value)
        yield


# ---------------------------------------------------------------------------
# Synthetic corpus
# ---------------------------------------------------------------------------

_TOPICS = ("travel", "security", "onboarding", "procurement", "facilities")
_SECTIONS = ("Scope", "Entitlements", "Approvals", "Exceptions")
_SENTENCES = (
    "The {topic} policy section on {section} gives each employee {n} days per calendar year.",
    "Requests under the {topic} policy reach the responsible manager within {n} working days.",
    "Contractors follow the {topic} rules on {section} unless the contract names another limit.",
    "The {topic} office reviews exceptions every {n} weeks and records the reason for each one.",
    "Amounts above {n}00 euros need the approval of the {topic} lead and the finance partner.",
    "Records about {section} are kept for {n} months and then removed from the {topic} archive.",
    "A site may set a stricter {topic} rule, but it may not extend the {section} limits.",
    "Questions about {section} go to the {topic} desk, which answers within {n} hours.",
)


@dataclass(frozen=True)
class CorpusChunk:
    document: int
    index: int
    text: str


def corpus_chunk(document: int, index: int, *, sentences: int = 34) -> CorpusChunk:
    """About 700 tokens (``CHUNK_SIZE_TOKENS``), one sentence per line."""
    topic, section = _TOPICS[document], _SECTIONS[index]
    lines = [
        _SENTENCES[i % len(_SENTENCES)].format(
            topic=topic, section=section.lower(), n=(document + 2) * (index + 1) + i
        )
        for i in range(sentences)
    ]
    return CorpusChunk(document, index, "\n".join(lines))


def corpus() -> list[CorpusChunk]:
    """Five documents with four chunks each."""
    return [corpus_chunk(d, i) for d in range(len(_TOPICS)) for i in range(len(_SECTIONS))]


# ---------------------------------------------------------------------------
# Recorded figures
# ---------------------------------------------------------------------------


def render_table(surface: str, report: dict[str, Any], *, unit: str) -> str:
    lines = [f"{surface} (tokens per {unit})", DISCLAIMER, ""]
    lines.append(
        f"{'plan':<44}{'calls':>7}{'input':>9}{'output':>8}{'repeated':>10}{'cacheable':>11}{'marked':>8}{'written':>9}{'unread':>8}{'cut':>5}"
    )
    for name, plan in report["plans"].items():
        total = plan["total"]
        units = report["units"]
        lines.append(
            f"{name:<44}{total['calls'] / units:>7.1f}{total['input_tokens'] / units:>9.0f}"
            f"{total['output_tokens'] / units:>8.0f}{total['repeated_tokens'] / units:>10.0f}"
            f"{total['cacheable_tokens'] / units:>11.0f}"
            f"{total['breakpoint_tokens'] / units:>8.0f}"
            f"{total['cache_write_tokens'] / units:>9.0f}"
            f"{total['unread_write_tokens'] / units:>8.0f}"
            f"{total['truncated_outputs'] / units:>5.1f}"
        )
    return "\n".join(lines)


def cut_outputs(plans: dict[str, Any], *, allowed: frozenset[tuple[str, str]]) -> list[str]:
    """``plan: stage`` of every output that was cut at its cap. A cut answer or verdict costs
    its tokens and is worth nothing, so a cap that saves tokens this way is a defect."""
    return [
        f"{name}: {stage}"
        for name, plan in plans.items()
        for stage, tokens in plan["stages"].items()
        if tokens["truncated_outputs"] and (name, stage) not in allowed
    ]


def over_budget(
    recorded: dict[str, Any], measured: dict[str, Any], *, tolerance: float
) -> list[str]:
    """The plans (and stages) whose calls or tokens grew beyond the recorded value."""
    problems: list[str] = []
    for name, expected in _rows(recorded):
        actual = dict(_rows(measured)).get(name)
        if actual is None:
            problems.append(f"{name}: not measured")
            continue
        for key in ("input_tokens", "output_tokens"):
            if actual[key] > expected[key] * (1 + tolerance):
                problems.append(f"{name}: {key} {actual[key]} > {expected[key]} recorded")
        if actual["calls"] > expected["calls"]:
            problems.append(f"{name}: calls {actual['calls']} > {expected['calls']} recorded")
    return problems


def _rows(report: dict[str, Any]) -> Iterable[tuple[str, dict[str, int]]]:
    for name, plan in report["plans"].items():
        yield name, plan["total"]
