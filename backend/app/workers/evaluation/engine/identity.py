"""What a run measured: its executor, fingerprint and config hash (R18-03).

Written once, when the run is planned. Fields that are not known yet stay ``None`` (judge
prompt version without a judge, RAG profile version for the chat pipeline, which resolves its
profile per question); the hash covers the fields that are known.
"""

from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.domains.evaluations.executors.registry import run_executor_name
from app.domains.evaluations.executors.types import EXECUTOR_CHAT_PIPELINE
from app.domains.evaluations.fingerprint import (
    RunFingerprint,
    build_fingerprint,
    hash_retrieval_settings,
)
from app.domains.evaluations.judge import JUDGE_METRICS
from app.domains.evaluations.judge.rubrics import versions
from app.domains.evaluations.question_rules import SPLIT_TEST
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.target import RunContext


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, str) and value.strip().isdigit():
        return _int_or_none(int(value.strip()))
    return None


def _text(value: Any, limit: int) -> str | None:
    """A short string for the fingerprint (it holds no free text); None when not a string."""
    if isinstance(value, str) and value.strip():
        return value.strip()[:limit]
    return None


def retrieval_settings(ctx: RunContext) -> dict[str, Any]:
    config = ctx.run_config
    settings_view: dict[str, Any] = {
        "top_k": config.top_k,
        "rerank": config.rerank,
        "pipeline": config.pipeline,
        "cache_mode": config.cache_mode,
        "selected_document_ids": sorted(str(item) for item in config.selected_document_ids),
        "setting_overrides": dict(config.setting_overrides),
        "temperature": 0.0,
        "seed": settings.evaluation_seed,
    }
    if config.split != SPLIT_TEST:
        # R18-04: runs on other splits measure other questions; the default adds nothing, so
        # the hash of a test split run is the one earlier runs of the engine have.
        settings_view["dataset_split"] = config.split
    return settings_view


def _answer_model(ctx: RunContext) -> str:
    profile = ctx.resolved_profile
    return profile.base_model if profile is not None else ctx.run_config.model_name


def _judge_model(ctx: RunContext) -> str | None:
    options = ctx.run_config.metric_options
    if not (options.faithfulness_enabled or options.answer_relevance_enabled):
        return None
    return options.judge_model_name or _answer_model(ctx)


def _judge_identity(ctx: RunContext) -> dict[str, str | None]:
    judge = ctx.judge
    if judge is None:
        return {}
    rubrics = versions(JUDGE_METRICS)
    return {
        "judge_provider": _text(judge.provider, 64),
        "judge_rubric_versions": ",".join(f"{name}:{rubrics[name]}" for name in sorted(rubrics)),
        "judge_limits": f"{judge.max_chunks}/{judge.max_chunk_chars}/{judge.max_answer_chars}",
    }


def build_run_fingerprint(
    ctx: RunContext,
    targets: list[ChunkingComparisonTarget],
    *,
    dataset_version: int | None,
) -> RunFingerprint:
    executor = run_executor_name(ctx)
    # The chat pipeline answers with the organization's chat profile and answer template, not
    # the evaluation profile and template resolved for this run: those are not what it used.
    chat = executor == EXECUTOR_CHAT_PIPELINE
    template = {} if chat else (ctx.prompt_template_metadata or {})
    primary = targets[0] if targets else None
    retrieval = getattr(facade(), "_query_retrieval_service", None)
    return build_fingerprint(
        application_version=_text(settings.api_version, 64),
        dataset_version=_int_or_none(dataset_version),
        executor=executor,
        prompt_template_version=_int_or_none(template.get("version_number")),
        chunking_profile_version=_int_or_none(primary.profile_version if primary else None),
        answer_model=None if chat else _text(_answer_model(ctx), 128),
        rerank_model=(
            _text(settings.rerank_default_model_name, 128) if ctx.run_config.rerank else None
        ),
        judge_model=_text(ctx.judge.model if ctx.judge else _judge_model(ctx), 128),
        judge_prompt_version=ctx.judge.prompt_version if ctx.judge else None,
        **_judge_identity(ctx),
        embedding_model=_text(getattr(retrieval, "embedding_model", None), 128),
        index_generation=_text(settings.document_index_version, 64),
        retrieval_settings_hash=hash_retrieval_settings(retrieval_settings(ctx)),
    )
