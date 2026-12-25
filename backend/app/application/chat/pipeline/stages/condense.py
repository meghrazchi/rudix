"""Follow-up questions: condense the question with the session history (1.2.0, R12-09).

Runs after the verified-answer shortcut and before the answer cache, so the cache key,
rewriting, retrieval, and the answer prompt all see the standalone question
(``ChatContext.question``). The stored user message keeps the question as asked.

``CHAT_HISTORY_MODE=off`` (the default) returns at once: nothing is read and no model is
called. Otherwise, for a grounded question in an existing session, the stage reads the
session summary and the last ``CHAT_HISTORY_RECENT_TURNS`` turns in one short session (owner
and organization checked again in the query), then asks the condense service. The model call
runs under the ``condense`` stage budget on the helper profile; an exhausted budget keeps the
question as asked. Logs carry codes and counts only, never question or history text.

A rewritten question passes the AI response policy topic check again (stage 2 checked only
the question as asked): a blocked topic that comes back from the history refuses the turn
exactly like a pre-generation block, and the stage records ``method=blocked``,
``reason=policy``.
"""

from __future__ import annotations

from fastapi import status

from app.application.chat.pipeline.aux_profile import aux_profile
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.stages._ledger import record_aux_usage
from app.application.chat.pipeline.stages._topics import topic_blocks_question
from app.application.chat.pipeline.stages.policies import run_with_budget
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.metrics_chat_history import record_chat_history_condense
from app.domains.chat.services.question_condense_service import CondenseResult


class CondenseStage:
    name = "condense"
    runs_when_terminal = False
    optional = False

    async def run(self, ctx: ChatContext) -> None:
        if settings.chat_history_mode != "condense":
            return
        state = ctx.history
        cfg = ctx.config
        assert cfg.answer_mode_result is not None
        if ctx.ids.new_chat_session or ctx.ids.chat_session_id is None:
            state.method = "new_session"
            return
        if (
            cfg.blocked
            or cfg.answer_mode_result.mode != "grounded"
            or cfg.scope_inventory_requested
        ):
            state.method = "not_grounded"
            # Counted so R12-11 can measure follow-ups that are answered without history.
            record_chat_history_condense("not_grounded")
            return
        req = ctx.request
        async with ctx.sessions.short() as db_session:
            history = await ctx.deps.chat_history_repository.load_recent(
                db_session,
                chat_session_id=ctx.ids.chat_session_id,
                organization_id=req.organization_id,
                user_id=req.user_id,
                recent_turns=settings.chat_history_recent_turns,
            )
        if history is None:
            # Stage 1 checked the owner; a session deleted since then has no history.
            state.method = "session_missing"
            return
        state.prior_turn_count = history.prior_turn_count
        state.turns_used = len(history.turns)
        state.summary_used = bool((history.summary or "").strip())
        outcome = await run_with_budget(
            ctx,
            "condense",
            lambda: ctx.deps.question_condense_service.condense(
                req.payload.question,
                history,
                boundary=ctx.context_boundary,
                resolved_profile=aux_profile(ctx, "condense"),
            ),
        )
        if not outcome.completed or outcome.value is None:
            state.method, state.reason = "fallback", "budget"
            record_chat_history_condense("fallback")
            return
        self._apply(ctx, outcome.value)
        # R19-05: the topics that block answers, on the rewritten question as well.
        if state.standalone_question is not None and await topic_blocks_question(
            ctx, state.standalone_question
        ):
            state.method, state.reason = "blocked", "policy"

    @staticmethod
    def _apply(ctx: ChatContext, result: CondenseResult) -> None:
        state = ctx.history
        state.method, state.reason = result.method, result.reason
        record_aux_usage(ctx, "condense", result.usage)
        if result.method == "model" and result.changed:
            state.standalone_question = result.question
            if CondenseStage._policy_blocks(ctx, result.question):
                state.method, state.reason = "blocked", "policy"
        record_chat_history_condense(state.method)
        if result.method in {"model", "fallback"}:
            log_query_event(
                event="query.history.condensed",
                organization_id=ctx.request.principal.organization_id,
                user_id=ctx.request.principal.user_id,
                job_id=ctx.job_id,
                method=state.method,
                reason=state.reason,
                rewritten=state.standalone_question is not None,
                turns_used=state.turns_used,
                summary_used=state.summary_used,
            )

    @staticmethod
    def _policy_blocks(ctx: ChatContext, standalone: str) -> bool:
        """Run the AI response policy topic check on the standalone question, as stage 2 did
        on the question as asked. A block refuses the turn like a pre-generation block: the
        result replaces ``config.ai_pre_result``, so the direct-answers stage returns the
        policy refusal and verification, audit, and usage record it as usual."""
        cfg = ctx.config
        assert cfg.ai_effective_policy is not None
        result = ctx.deps.ai_policy_engine.evaluate_pre_generation(
            standalone, cfg.ai_effective_policy
        )
        if not result.blocked:
            return False
        cfg.ai_pre_result = result
        ctx.generation.not_found = True
        log_query_event(
            event="query.rejected.policy_topic_blocked",
            organization_id=ctx.request.principal.organization_id,
            user_id=ctx.request.principal.user_id,
            job_id=ctx.job_id,
            status_code=status.HTTP_200_OK,
            violated_rules=result.violated_rules,
            source="condensed_question",
        )
        return True
