"""Per-stage model profile for the auxiliary pipeline calls (R12-02)."""

from __future__ import annotations

from app.application.chat.pipeline.context import ChatContext
from app.core.config import settings
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.chat.services.aux_stage_routing import profile_for_stage


def aux_profile(ctx: ChatContext, stage: str) -> ResolvedTaskProfile | None:
    """The ``utility`` (or, per ``AUX_STAGE_TASK_TYPES``, ``chat``) profile for ``stage``."""
    cfg = ctx.config
    return profile_for_stage(
        stage,
        chat=cfg.chat_profile,
        utility=cfg.utility_profile,
        overrides=settings.aux_stage_task_types,
    )
