"""Cheap repair of a malformed answer before a full regeneration (R12-06).

A model answer that fails to parse used to cost a second full generation (the whole prompt
again). Now, in order:

1. **deterministic**: strip code fences and surrounding prose, drop trailing commas, close a
   truncated string, array, or object (inside ``citations`` only complete elements are
   kept: a truncated reference is dropped, never completed); no model call.
2. **utility**: one short call with only the malformed output and the answer schema (never
   the prompt or the retrieved context), on the helper model.
3. **regenerate**: the full call again, as before (the caller's retry loop).

The malformed output can hold document text, so step 2 wraps it in the request's context
boundary like any other untrusted text, and a repaired answer is accepted only when every
chunk it cites already appears in the malformed output: repair never adds a citation.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.metrics import record_chat_answer_repair
from app.domains.ai.providers.protocols import (
    ChatCompletionProvider,
    ChatCompletionRequest,
    ResponseSchema,
)
from app.domains.chat.services.answer_output import ParsedLLMOutput
from app.domains.chat.services.aux_llm import AuxCallUsage, AuxRoute, usage_from_response
from app.domains.chat.services.prompt_cache import untrusted_completion_request
from app.domains.chat.services.source_markers import marker_like
from app.domains.chat.services.untrusted_context import (
    neutralise_markers,
    new_context_boundary,
    wrap_context,
)

STEP_DETERMINISTIC = "deterministic"
STEP_UTILITY = "utility"
STEP_REGENERATE = "regenerate"

OUTCOME_SUCCESS = "success"
OUTCOME_FAILED = "failed"
OUTCOME_REJECTED = "rejected"
OUTCOME_ERROR = "error"

if TYPE_CHECKING:
    from app.domains.ai.profile.schemas import ResolvedTaskProfile

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?```\s*$", re.DOTALL)
_OPEN_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")
_CITATIONS_KEY_RE = re.compile(r'"citations"\s*:\s*$')
_CITED_CHUNK_RE = re.compile(r'"chunk_id"\s*:\s*"((?:[^"\\]|\\.)*)"')
_REPAIR_MIN_TOKENS = 256
_REPAIR_MAX_TOKENS = 4096

ANSWER_RESPONSE_SCHEMA = ResponseSchema(
    name="rudix_answer",
    strict=False,
    schema={
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "not_found": {"type": "boolean"},
            "citations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "document_id": {"type": "string"},
                        "chunk_id": {"type": "string"},
                        "filename": {"type": ["string", "null"]},
                        "page_number": {"type": ["integer", "null"]},
                        "text_snippet": {"type": ["string", "null"]},
                    },
                    "required": ["chunk_id"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["answer", "not_found", "citations"],
        "additionalProperties": False,
    },
)

_REPAIR_SYSTEM_MESSAGE = (
    "You repair malformed JSON. Return one valid JSON object with the keys answer (string), "
    "not_found (boolean), and citations (array of objects with chunk_id and optionally "
    "document_id, filename, page_number, text_snippet). Keep every value of the input "
    "exactly as it is; fix only the syntax. Never add, remove, or reword content, and never "
    "add a citation that is not in the input."
)


def structured_output_enabled() -> bool:
    return settings.chat_answer_structured_output_enabled


def repair_enabled() -> bool:
    return settings.chat_answer_repair_enabled


def repair_model_enabled() -> bool:
    return settings.chat_answer_repair_enabled and settings.chat_answer_repair_model_enabled


def _strip_fences(text: str) -> str:
    match = _FENCE_RE.match(text)
    if match is not None:
        return match.group(1)
    return _OPEN_FENCE_RE.sub("", text, count=1)


def _close_truncated(text: str) -> str:
    """Close an unterminated string, array, or object at the end of ``text``.

    Inside the ``citations`` array only complete elements are kept: a truncated element is
    cut back to the last complete one, so a reference cut mid-string (``"c1`` of ``"c12"``)
    never becomes a citation of another, real chunk.
    """
    # Each open container: its closer and whether it is the citations array.
    stack: list[tuple[str, bool]] = []
    in_string = False
    escaped = False
    # Where the citations array's complete elements end (``None`` outside it).
    citations_cut: int | None = None
    citations_depth = 0
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            is_citations = char == "[" and _CITATIONS_KEY_RE.search(text[:index]) is not None
            stack.append(("}" if char == "{" else "]", is_citations))
            if is_citations and citations_cut is None:
                citations_cut, citations_depth = index + 1, len(stack)
        elif char in "}]" and stack:
            _, closed_citations = stack.pop()
            if closed_citations and len(stack) + 1 == citations_depth:
                citations_cut = None
            elif citations_cut is not None and len(stack) == citations_depth:
                citations_cut = index + 1
        elif char == "," and citations_cut is not None and len(stack) == citations_depth:
            citations_cut = index
    if citations_cut is not None:
        # Truncated inside the citations array: drop its incomplete last element.
        return text[:citations_cut] + "".join(c for c, _ in reversed(stack[:citations_depth]))
    closed = text
    if in_string:
        # A dangling escape would swallow the closing quote.
        closed = closed[:-1] if escaped else closed
        closed += '"'
    closed = closed.rstrip()
    if closed.endswith(","):
        closed = closed[:-1]
    return closed + "".join(c for c, _ in reversed(stack))


def repair_json_text(raw_text: str) -> ParsedLLMOutput | None:
    """The answer a deterministic repair of ``raw_text`` yields, ``None`` when it cannot."""
    body = _strip_fences(raw_text)
    start = body.find("{")
    if start == -1:
        return None
    body = body[start:]
    end = body.rfind("}")
    candidates = [body[: end + 1]] if end != -1 else []
    candidates.append(body)
    for candidate in candidates:
        for text in (candidate, _close_truncated(candidate)):
            cleaned = _TRAILING_COMMA_RE.sub(r"\1", text)
            try:
                return ParsedLLMOutput.model_validate(json.loads(cleaned))
            except (ValueError, TypeError):
                continue
    return None


def looks_repairable(raw_text: str) -> bool:
    """A model repair is worth a call only for an attempted JSON object of bounded size."""
    return "{" in raw_text and len(raw_text) <= settings.chat_answer_repair_max_input_chars


def build_repair_request(
    raw_text: str, *, model: str, boundary: str | None = None
) -> ChatCompletionRequest:
    """The step-2 request: the schema in the system message, the malformed output wrapped in
    a fresh context boundary; no prompt, question, or retrieved context."""
    boundary = boundary or new_context_boundary()
    prompt = "Repair this malformed answer JSON. Output only the JSON object.\n\n" + wrap_context(
        neutralise_markers(raw_text), boundary
    )
    return untrusted_completion_request(
        prompt=prompt,
        system_message=_REPAIR_SYSTEM_MESSAGE,
        boundary=boundary,
        model=model,
        max_tokens=repair_max_tokens(len(raw_text)),
    )


def repair_max_tokens(raw_chars: int) -> int:
    """A bound on the repaired JSON: about the input length in tokens plus a margin."""
    return max(_REPAIR_MIN_TOKENS, min(_REPAIR_MAX_TOKENS, raw_chars // 2 + 128))


def _normalise_ref(value: str) -> str:
    """Normalise a chunk reference the way ``resolve_citation_refs`` does."""
    return value.strip().strip("[]").strip().lower()


def accept_repair(raw_text: str, repaired: ParsedLLMOutput) -> bool:
    """True when every chunk the repaired answer cites is one the malformed output cites
    (whole references, compared after the normalisation citation resolution applies), and
    its text has no source marker that the malformed output lacks."""
    if not marker_like(repaired.answer) <= marker_like(raw_text):
        return False
    cited = {_normalise_ref(m) for m in _CITED_CHUNK_RE.findall(raw_text)}
    return all(c.chunk_id and _normalise_ref(c.chunk_id) in cited for c in repaired.citations)


def parse_repair_response(content: str) -> ParsedLLMOutput | None:
    """Parse a step-2 reply strictly, tolerating only code fences."""
    try:
        payload: Any = json.loads(_strip_fences(content).strip())
        return ParsedLLMOutput.model_validate(payload)
    except (ValueError, TypeError):
        return None


@dataclass
class RepairRoute:
    """Where step 2 runs and what it cost: ``usage`` collects each completed call."""

    provider: ChatCompletionProvider
    provider_key: str
    model_name: str
    task_type: str | None = None
    usage: list[AuxCallUsage] = field(default_factory=list)


async def repair_with_model(route: RepairRoute, raw_text: str) -> ParsedLLMOutput | None:
    """Step 2: one helper-model call with the malformed output; ``None`` when it fails or
    its answer is not accepted. Records the step metric and keeps the usage."""
    request = build_repair_request(raw_text, model=route.model_name)
    try:
        with llm_task(route.task_type):
            response = await route.provider.complete(request)
    except Exception:
        # Provider detail stays out of the result; the caller regenerates.
        record_chat_answer_repair(STEP_UTILITY, OUTCOME_ERROR)
        return None
    aux_route = AuxRoute(provider_key=route.provider_key, model_name=route.model_name)
    route.usage.append(usage_from_response(aux_route, response))
    repaired = parse_repair_response(response.content or "")
    if repaired is None:
        record_chat_answer_repair(STEP_UTILITY, OUTCOME_FAILED)
        return None
    if not accept_repair(raw_text, repaired):
        record_chat_answer_repair(STEP_UTILITY, OUTCOME_REJECTED)
        return None
    record_chat_answer_repair(STEP_UTILITY, OUTCOME_SUCCESS)
    return repaired


@dataclass(frozen=True)
class RepairSpec:
    """Where the model-repair step runs; ``provider_key`` ``None`` keeps the service's
    default provider."""

    provider_key: str | None
    model_name: str
    task_type: str | None = None


@dataclass
class RepairState:
    """The model-repair step of one answer call: its route is resolved on first use and
    its usage collected for the ledger."""

    spec: RepairSpec
    route: RepairRoute | None = None


def repair_state(profile: ResolvedTaskProfile | None, default_model: str) -> RepairState | None:
    """The model-repair route: the helper profile, else the answer's profile, else the
    service defaults. ``None`` while the model step is disabled."""
    if not repair_model_enabled():
        return None
    if profile is None:
        return RepairState(RepairSpec(None, default_model))
    return RepairState(
        RepairSpec(profile.provider_type, profile.base_model, profile.task_type.value)
    )


def collect_repair_usage(repair: RepairState | None) -> tuple[AuxCallUsage, ...]:
    if repair is None or repair.route is None:
        return ()
    return tuple(repair.route.usage)


async def repair_output(
    raw_text: str,
    repair: RepairState | None,
    make_route: Callable[[RepairSpec], RepairRoute],
) -> ParsedLLMOutput | None:
    """Steps 1 and 2 of the repair ladder; ``None`` sends the caller on to the full
    regeneration. Disabled (``CHAT_ANSWER_REPAIR_ENABLED``) it does nothing."""
    if not repair_enabled():
        return None
    repaired = repair_json_text(raw_text)
    if repaired is not None:
        record_chat_answer_repair(STEP_DETERMINISTIC, OUTCOME_SUCCESS)
        return repaired
    record_chat_answer_repair(STEP_DETERMINISTIC, OUTCOME_FAILED)
    if repair is None or not repair_model_enabled() or not looks_repairable(raw_text):
        return None
    if repair.route is None:
        try:
            repair.route = make_route(repair.spec)
        except Exception:
            record_chat_answer_repair(STEP_UTILITY, OUTCOME_ERROR)
            return None
    return await repair_with_model(repair.route, raw_text)
