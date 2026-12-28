from __future__ import annotations

from dataclasses import dataclass

from app.core.config import settings
from app.core.token_profile import token_flag
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.answer_prompt_layout import (
    ANSWER_SYSTEM_TEMPLATE,
    CUSTOM_TEMPLATE_SYSTEM_MESSAGE,
    LEAN_ANSWER_SYSTEM_TEMPLATE,
    LEAN_MARKED_REFERENCE_RULE,
    LEAN_REFERENCE_RULE,
    answer_user_message,
    lean_answer_user_message,
    request_instructions,
)
from app.domains.chat.services.page_label import page_line, real_page
from app.domains.chat.services.prompt_cache import (
    PromptLayout,
    prompt_cache_key,
    prompt_cache_layout_enabled,
)
from app.domains.chat.services.source_markers import MarkerSpec
from app.domains.chat.services.untrusted_context import (
    declare_boundary,
    neutralise_markers,
    new_context_boundary,
    untrusted_context_rule,
    with_untrusted_system_rule,
    wrap_context,
)
from app.domains.prompt_templates.services.defaults import ANSWER_GENERATION_TEMPLATE
from app.domains.prompt_templates.services.rendering import render_prompt_template

_LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "ar": "Arabic",
    "fa": "Persian",
}


@dataclass(frozen=True)
class PromptContextChunk:
    document_id: str
    chunk_id: str
    filename: str
    page_number: int | None
    text: str
    similarity_score: float | None = None
    original_rank: int | None = None
    rerank_score: float | None = None
    rerank_rank: int | None = None
    final_rank: int | None = None


def _allowed_chunk_ids(chunks: list[PromptContextChunk]) -> str:
    return ", ".join(chunk.chunk_id for chunk in chunks) if chunks else "<none>"


def _context_blocks(chunks: list[PromptContextChunk], boundary: str) -> str:
    """Every chunk wrapped between the boundary markers, its ``<<<`` sequences neutralised."""
    context_lines = [
        wrap_context(
            f"[{index}]\n"
            f"document_id={chunk.document_id}\n"
            f"chunk_id={chunk.chunk_id}\n"
            f"filename={neutralise_markers(chunk.filename)}\n"
            f"{page_line(chunk.filename, chunk.page_number)}"
            f"similarity_score={chunk.similarity_score}\n"
            f"original_rank={chunk.original_rank}\n"
            f"rerank_score={chunk.rerank_score}\n"
            f"rerank_rank={chunk.rerank_rank}\n"
            f"final_rank={chunk.final_rank}\n"
            f"text:\n{neutralise_markers(chunk.text)}",
            boundary,
        )
        for index, chunk in enumerate(chunks, start=1)
    ]
    return "\n\n".join(context_lines) if context_lines else "<none>"


def citation_ref(index: int) -> str:
    """The short reference of the ``index``-th (1-based) context block (R12-05)."""
    return f"c{index}"


def _lean_header_filename(filename: str) -> str:
    return " ".join(neutralise_markers(filename).split())


def _lean_context_blocks(chunks: list[PromptContextChunk], boundary: str) -> str:
    """R12-05: each block opens with one header line, ``[c3] policy.pdf p.4``; IDs, ranks,
    and scores stay out of the prompt (they are in the debug metadata)."""
    blocks = []
    for index, chunk in enumerate(chunks, start=1):
        number = real_page(chunk.filename, chunk.page_number)
        page = f" p.{number}" if number is not None else ""
        header = f"[{citation_ref(index)}] {_lean_header_filename(chunk.filename)}{page}"
        blocks.append(wrap_context(f"{header}\n{neutralise_markers(chunk.text)}", boundary))
    return "\n\n".join(blocks) if blocks else "<none>"


def _lean_allowed_refs(chunks: list[PromptContextChunk]) -> str:
    refs = [citation_ref(index) for index in range(1, len(chunks) + 1)]
    return ", ".join(refs) if refs else "<none>"


def lean_citation_refs(chunks: list[PromptContextChunk]) -> dict[str, ParsedCitation]:
    """Short reference to the full citation joined back after generation (no snippet: the
    server fills it from the cited chunk)."""
    return {
        citation_ref(index): ParsedCitation(
            document_id=chunk.document_id,
            chunk_id=chunk.chunk_id,
            filename=chunk.filename,
            page_number=chunk.page_number,
        )
        for index, chunk in enumerate(chunks, start=1)
    }


def _language_instruction(answer_language: str | None, *, numbered: bool = True) -> str:
    """Return a language instruction line or empty string."""
    if not answer_language:
        return ""
    language_name = _LANGUAGE_NAMES.get(answer_language, answer_language.upper())
    return (
        f"{'11. ' if numbered else ''}Write the answer in {language_name}. "
        "Citations must reference original source text exactly as written, regardless of language.\n"
    )


def _marker_spec(
    chunks: list[PromptContextChunk], question: str, conflict_context: str
) -> MarkerSpec | None:
    """The source markers of this request, unlike any text in its untrusted parts."""
    if not settings.chat_sentence_sources_enabled or not chunks:
        return None
    texts = [text for chunk in chunks for text in (chunk.filename, chunk.text)]
    return MarkerSpec.for_context(len(chunks), [question, conflict_context, *texts])


def _with_marker_rule(rules: str, markers: MarkerSpec | None) -> str:
    return rules if markers is None else f"{rules}\n\n{markers.rule()}"


def _is_default_template(template: str | None) -> bool:
    return template is None or template.strip() == ANSWER_GENERATION_TEMPLATE.strip()


class PromptService:
    """Builds grounded prompts with strict source and injection rules."""

    def build_prompt(
        self,
        *,
        question: str,
        chunks: list[PromptContextChunk],
        not_found_answer: str,
        conflict_context: str = "",
        strategy_instruction: str = "",
        answer_language: str | None = None,
        template: str | None = None,
        context_boundary: str | None = None,
    ) -> str:
        """Render the answer prompt.

        Each context block sits between ``<<<CONTEXT {b}>>>`` and ``<<<END CONTEXT {b}>>>``
        lines, where ``b`` is ``context_boundary`` or a fresh random token; any ``<<<`` in
        the chunk text is neutralised. The untrusted-context rule is prepended in code, so
        an organisation-edited template cannot drop it (R05-09).
        """
        boundary = context_boundary or new_context_boundary()
        allowed_chunk_ids_text = _allowed_chunk_ids(chunks)
        context_block = _context_blocks(chunks, boundary)
        lang_rule = _language_instruction(answer_language)
        rendered = render_prompt_template(
            template or ANSWER_GENERATION_TEMPLATE,
            {
                "question": question,
                "context_blocks": context_block,
                "allowed_chunk_ids": allowed_chunk_ids_text,
                "not_found_answer": not_found_answer,
                "conflict_context": conflict_context,
                "strategy_instruction": strategy_instruction,
                "answer_language_instruction": lang_rule,
            },
        )
        return f"{untrusted_context_rule(boundary)}\n\n{rendered}"

    def build_prompt_layout(
        self,
        *,
        question: str,
        chunks: list[PromptContextChunk],
        not_found_answer: str,
        conflict_context: str = "",
        strategy_instruction: str = "",
        answer_language: str | None = None,
        template: str | None = None,
        context_boundary: str | None = None,
        organization_id: object | None = None,
    ) -> PromptLayout:
        """The answer prompt as a system and a user message (R12-04).

        With ``PROMPT_CACHE_LAYOUT_ENABLED`` off this is ``build_prompt`` unchanged (legacy
        layout). On, the system message holds the static rules and schema plus the
        boundary-free untrusted-context rule, and the user message opens with the boundary
        declaration, so no untrusted text (question, context, conflict guidance) comes
        before it. An organization-edited template is sent whole in the user message.
        R12-05: with ``CHAT_LEAN_PROMPT_ENABLED`` the default template is sent in its lean
        version (``_lean_layout``), in either layout.
        With ``CHAT_SENTENCE_SOURCES_ENABLED`` the prompt also asks for source markers. The
        rule is added in code, so an organization-edited template has it too, and the layout
        names the markers for the caller, who has to take them out of the answer.
        """
        markers = _marker_spec(chunks, question, conflict_context)
        if token_flag("chat_lean_prompt_enabled") and _is_default_template(template):
            return self._lean_layout(
                question=question,
                chunks=chunks,
                not_found_answer=not_found_answer,
                conflict_context=conflict_context,
                strategy_instruction=strategy_instruction,
                answer_language=answer_language,
                boundary=context_boundary or new_context_boundary(),
                organization_id=organization_id,
                markers=markers,
            )
        if not prompt_cache_layout_enabled():
            boundary = context_boundary or new_context_boundary()
            prompt = self.build_prompt(
                question=question,
                chunks=chunks,
                not_found_answer=not_found_answer,
                conflict_context=conflict_context,
                strategy_instruction=strategy_instruction,
                answer_language=answer_language,
                template=template,
                context_boundary=boundary,
            )
            if markers is not None:
                # Directly behind the untrusted-context rule, in front of the template.
                rule = untrusted_context_rule(boundary)
                prompt = _with_marker_rule(rule, markers) + prompt.removeprefix(rule)
            return PromptLayout(prompt=prompt, source_markers=markers)
        boundary = context_boundary or new_context_boundary()
        if _is_default_template(template):
            system = render_prompt_template(
                ANSWER_SYSTEM_TEMPLATE, {"not_found_answer": not_found_answer}
            )
            body = answer_user_message(
                instructions=request_instructions(
                    strategy_instruction=strategy_instruction,
                    conflict_context=conflict_context,
                    language_instruction=_language_instruction(answer_language, numbered=False),
                ),
                allowed_chunk_ids=_allowed_chunk_ids(chunks),
                question=question,
                context_blocks=_context_blocks(chunks, boundary),
            )
        else:
            assert template is not None
            system = CUSTOM_TEMPLATE_SYSTEM_MESSAGE
            body = render_prompt_template(
                template,
                {
                    "question": question,
                    "context_blocks": _context_blocks(chunks, boundary),
                    "allowed_chunk_ids": _allowed_chunk_ids(chunks),
                    "not_found_answer": not_found_answer,
                    "conflict_context": conflict_context,
                    "strategy_instruction": strategy_instruction,
                    "answer_language_instruction": _language_instruction(answer_language),
                },
            )
        system_message = with_untrusted_system_rule(_with_marker_rule(system, markers))
        return PromptLayout(
            prompt=declare_boundary(body, boundary),
            system_message=system_message,
            cache_key=prompt_cache_key(organization_id, system_message),
            source_markers=markers,
        )

    @staticmethod
    def _lean_layout(
        *,
        question: str,
        chunks: list[PromptContextChunk],
        not_found_answer: str,
        conflict_context: str,
        strategy_instruction: str,
        answer_language: str | None,
        boundary: str,
        organization_id: object | None,
        markers: MarkerSpec | None,
    ) -> PromptLayout:
        """The lean answer prompt (R12-05). Cache layout: the static lean rules are the
        system message and the user message opens with the boundary declaration. Legacy
        layout: one prompt, the boundary rule first, then the rules and the request part."""
        rules = render_prompt_template(
            LEAN_ANSWER_SYSTEM_TEMPLATE,
            {
                "not_found_answer": not_found_answer,
                "reference_rule": LEAN_REFERENCE_RULE
                if markers is None
                else LEAN_MARKED_REFERENCE_RULE,
            },
        )
        rules = _with_marker_rule(rules, markers)
        body = lean_answer_user_message(
            instructions=request_instructions(
                strategy_instruction=strategy_instruction,
                conflict_context=conflict_context,
                language_instruction=_language_instruction(answer_language, numbered=False),
            ),
            allowed_refs=_lean_allowed_refs(chunks),
            question=question,
            context_blocks=_lean_context_blocks(chunks, boundary),
        )
        refs = lean_citation_refs(chunks)
        if not prompt_cache_layout_enabled():
            return PromptLayout(
                prompt=f"{untrusted_context_rule(boundary)}\n\n{rules}\n\n{body}",
                citation_refs=refs,
                source_markers=markers,
            )
        system_message = with_untrusted_system_rule(rules)
        return PromptLayout(
            prompt=declare_boundary(body, boundary),
            system_message=system_message,
            cache_key=prompt_cache_key(organization_id, system_message),
            citation_refs=refs,
            source_markers=markers,
        )

    def build_guidance_prompt(
        self,
        *,
        question: str,
        answer_language: str | None = None,
    ) -> str:
        """Builds a prompt for safe Rudix product guidance (no-RAG) mode."""
        lang_rule = _language_instruction(answer_language)
        return (
            "You are a Rudix product guidance assistant.\n"
            "Help with onboarding, UI explanations, empty-state suggestions, source-scope selection, "
            "and how to use Rudix.\n"
            "Follow these rules:\n"
            "1. Never invent citations, document references, policy claims, or business facts.\n"
            "2. If the question needs evidence from uploaded documents, connectors, or external sources, "
            "say that a source-grounded answer is required.\n"
            "3. Return compact JSON only; no markdown, no code fences, no extra keys.\n"
            f"{lang_rule}"
            "Return ONLY a valid JSON object with keys: answer, not_found, citations.\n"
            "JSON schema:\n"
            "{\n"
            '  "answer": "string",\n'
            '  "not_found": false,\n'
            '  "citations": []\n'
            "}\n\n"
            "If the question is outside Rudix product guidance, answer that the user needs a source-grounded "
            "response instead.\n\n"
            "User question:\n"
            "<<QUESTION_START>>\n"
            f"{question}\n"
            "<<QUESTION_END>>"
        )
