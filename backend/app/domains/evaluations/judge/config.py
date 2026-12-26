"""The judge configuration of a run, resolved like other task profiles (R18-06).

Order: the run's ``metric_options.judge_model_name`` (on the evaluation profile's provider,
as before engine v2), else the organization's ``evaluation_judge`` profile, else the deployment's
``EVALUATION_JUDGE_PROVIDER`` / ``EVALUATION_JUDGE_MODEL``, else the run's evaluation profile
(what judged before this release). Retrieved text goes to the judge, so the organization's
provider policy is checked first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.ai.profile.service import (
    check_provider_key_governance,
    default_model_for_provider,
    load_provider_policy,
    resolve_task_profile,
)
from app.domains.evaluations.fingerprint import hash_json
from app.domains.evaluations.judge import JUDGE_METRICS
from app.domains.evaluations.judge.rubrics import PROMPT_VERSION, Limits, versions

logger = get_logger("evaluation.judge")

ERROR_PROVIDER_NOT_ALLOWED = "provider_not_allowed"


@dataclass(frozen=True)
class JudgeConfig:
    provider: str
    model: str
    prompt_version: str = PROMPT_VERSION
    max_chunks: int = 6
    max_chunk_chars: int = 1200
    max_answer_chars: int = 6000
    max_output_tokens: int = 1200
    same_model_as_answer: bool = False
    # Set when the organization's provider policy forbids the judge: nothing is sent.
    blocked_code: str | None = None

    @property
    def limits(self) -> Limits:
        return Limits(self.max_chunks, self.max_chunk_chars, self.max_answer_chars)

    @property
    def digest(self) -> str:
        """Identifies the judge a calibration was measured on."""
        return hash_json(
            {
                "provider": self.provider,
                "model": self.model,
                "rubrics": versions(JUDGE_METRICS),
                "limits": [self.max_chunks, self.max_chunk_chars, self.max_answer_chars],
            }
        )

    def to_state(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> JudgeConfig:
        fields = cls.__dataclass_fields__
        return cls(**{key: value for key, value in state.items() if key in fields})


def _config(provider: str, model: str, **extra: Any) -> JudgeConfig:
    return JudgeConfig(
        provider=provider,
        model=model,
        max_chunks=settings.evaluation_judge_max_chunks,
        max_chunk_chars=settings.evaluation_judge_max_chunk_chars,
        max_answer_chars=settings.evaluation_judge_max_answer_chars,
        max_output_tokens=settings.evaluation_judge_max_output_tokens,
        **extra,
    )


async def resolve_judge_config(
    session: AsyncSession,
    *,
    organization_id: UUID,
    evaluation_profile: ResolvedTaskProfile | None,
    answer_model: tuple[str, str] | None = None,
    run_model: str | None = None,
) -> JudgeConfig:
    """``answer_model`` is the ``(provider, model)`` that answers, to flag self-judging."""
    profile = await resolve_task_profile(
        session, organization_id=organization_id, task_type=TaskType.evaluation_judge
    )
    policy = await load_provider_policy(session, organization_id)

    def allowed(provider: str) -> bool:
        try:
            check_provider_key_governance(provider, policy)
        except Exception:
            return False
        return True

    blocked: str | None = None
    fallback = evaluation_profile or profile
    if run_model:
        provider, model = fallback.provider_type, run_model
        if not allowed(provider):
            blocked = ERROR_PROVIDER_NOT_ALLOWED
    elif profile.source != ProfileSource.env_default:
        provider, model = profile.provider_type, profile.base_model
        if not allowed(provider):
            blocked = ERROR_PROVIDER_NOT_ALLOWED
    else:
        provider = settings.evaluation_judge_provider.strip()
        model = settings.evaluation_judge_model.strip()
        if provider or model:
            provider = provider or fallback.provider_type
            model = model or default_model_for_provider(provider)
        if not provider or not allowed(provider):
            provider, model = fallback.provider_type, fallback.base_model
            if not allowed(provider):
                blocked = ERROR_PROVIDER_NOT_ALLOWED
    same = answer_model == (provider, model)
    if same:
        logger.warning(
            "evaluation.judge.same_model_as_answer",
            organization_id=str(organization_id),
            provider=provider,
            model=model,
        )
    return _config(provider, model, same_model_as_answer=same, blocked_code=blocked)
