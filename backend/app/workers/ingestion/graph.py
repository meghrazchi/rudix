"""Inline graph extraction and graph status helpers (moved from document_tasks, R06-01).

Behaviour is unchanged. Collaborators (graph service, extraction services, session
factory, the status helper itself) are read from the facade through ``current_deps()``
at call time, so rebinding them on ``app.workers.document_tasks`` still takes effect.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from app.core.config import settings
from app.core.llm_call_context import llm_task, llm_usage_ledger
from app.core.token_profile import token_flag, token_profile_scope
from app.domains.graph.services.extraction_routing import (
    ExtractionRoute,
    ExtractionUsage,
    resolve_extraction_route,
)
from app.domains.model_provider.services.token_profile_service import organization_token_profile
from app.models.enums import GraphExtractionStatus
from app.workers.ingestion.deps import current_deps
from app.workers.ingestion.errors import DocumentPipelineTransientError
from app.workers.ingestion.graph_rows import (
    collect_entity_writes,
    document_provenance,
    relation_rows,
    write_entity_rows,
)
from app.workers.ingestion.graph_usage import record_extraction_usage
from app.workers.ingestion.recorder import PipelineRunRecorder


async def _update_document_graph_status_async(
    document_id: UUID,
    *,
    status: str,
    run_id: UUID | None = None,
) -> None:
    deps = current_deps()
    if deps.SessionLocal.kw.get("bind") is not None:
        bind = deps.SessionLocal.kw["bind"]
        dialect_name = getattr(getattr(bind, "dialect", None), "name", None)
        if dialect_name == "sqlite":
            return
    # Use a short lock_timeout so this never blocks indefinitely when the outer
    # pipeline session holds the documents row lock (e.g. during graph extraction).
    # If the lock can't be acquired, skip the status update rather than deadlocking.
    try:
        async with deps.SessionLocal() as session:
            await session.execute(text("SET LOCAL lock_timeout = '3s'"))
            await deps.document_repository.update_document_graph_status(
                session,
                document_id=document_id,
                graph_extraction_status=status,
                graph_extraction_run_id=run_id,
            )
            await session.commit()
    except Exception:
        deps.log_document_event(
            event="document.graph_status.lock_skipped",
            document_id=str(document_id),
            status_code=status,
        )


async def _run_document_graph_extraction_async(
    document: Any,
    *,
    request_id: str | None,
    organization_id: str | None,
    user_id: str | None,
    pipeline_type: str,
    chunk_pairs: list[tuple[int, str]],
    chunk_id_by_index: dict[int, UUID | None],
    page_by_index: dict[int, int | None],
    pipeline_recorder: PipelineRunRecorder | None = None,
    clear_existing_facts: bool = False,
) -> dict[str, int]:
    deps = current_deps()
    if not settings.enterprise_graph_enabled or not settings.feature_enable_entity_extraction:
        await deps.update_document_graph_status_async(
            document.id,
            status=GraphExtractionStatus.skipped.value,
            run_id=None,
        )
        return {"entity_count": 0, "relation_count": 0}

    # R14-04: the organization's provider (and, by option, its utility profile); every call
    # is traced with the document id and the route's task type (``graph_extraction`` or
    # ``utility``, as on the usage event), and the cost is recorded once per document.
    route = await resolve_extraction_route(
        document.organization_id, session_factory=deps.SessionLocal
    )
    usage = ExtractionUsage()
    token_profile = await _organization_profile(deps, document.organization_id)
    with (
        llm_task(route.task_type, document_id=document.id),
        llm_usage_ledger(),
        token_profile_scope(token_profile),
    ):
        try:
            return await _extract_document_graph(
                deps,
                document,
                request_id=request_id,
                organization_id=organization_id,
                user_id=user_id,
                chunk_pairs=chunk_pairs,
                chunk_id_by_index=chunk_id_by_index,
                page_by_index=page_by_index,
                pipeline_recorder=pipeline_recorder,
                clear_existing_facts=clear_existing_facts,
                route=route,
                usage=usage,
            )
        finally:
            await record_extraction_usage(deps, document, usage, route=route)


async def _organization_profile(deps: Any, organization_id: UUID) -> str | None:
    """The organization's token profile; an unreadable one keeps the deployment's, so a
    settings read never fails an extraction."""
    try:
        async with deps.SessionLocal() as session:
            return await organization_token_profile(session, organization_id)
    except Exception as exc:
        deps.log_document_event(
            event="document.graph_extraction.token_profile_unavailable",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return None


def combined_arguments() -> dict[str, bool]:
    """Ask the entity pass for the relations too (``GRAPH_EXTRACTION_COMBINED_ENABLED``)."""
    combined = settings.feature_enable_relation_extraction and token_flag(
        "graph_extraction_combined_enabled"
    )
    return {"with_relations": True} if combined else {}


def _merge_usage(usage: ExtractionUsage, result: Any) -> None:
    found = getattr(result, "usage", None)
    if isinstance(found, ExtractionUsage):
        usage.merge(found)


async def _extract_document_graph(
    deps: Any,
    document: Any,
    *,
    request_id: str | None,
    organization_id: str | None,
    user_id: str | None,
    chunk_pairs: list[tuple[int, str]],
    chunk_id_by_index: dict[int, UUID | None],
    page_by_index: dict[int, int | None],
    pipeline_recorder: PipelineRunRecorder | None,
    clear_existing_facts: bool,
    route: ExtractionRoute,
    usage: ExtractionUsage,
) -> dict[str, int]:
    graph_run_id = uuid4()
    previous_graph_run_id = getattr(document, "graph_extraction_run_id", None)
    resolved_organization_id = organization_id or str(document.organization_id)
    resolved_user_id = user_id or str(document.uploaded_by_user_id)

    await deps.update_document_graph_status_async(
        document.id,
        status=GraphExtractionStatus.extracting.value,
        run_id=graph_run_id,
    )
    if clear_existing_facts:
        cleanup_kwargs: dict[str, UUID | str] = {
            "organization_id": document.organization_id,
            "document_id": document.id,
        }
        if previous_graph_run_id is not None:
            cleanup_kwargs["extraction_run_id"] = previous_graph_run_id
        await deps.graph_service.clear_document_graph_facts(
            **cleanup_kwargs,
        )

    entity_count = 0
    relation_count = 0
    _entity_result = None
    _rel_result = None
    _chunk_pairs = [(index, text) for index, text in chunk_pairs if text.strip()]
    _page_by_index = page_by_index
    _provenance = await document_provenance(deps, document)

    _extraction_run_id = uuid4()
    if pipeline_recorder is not None:
        await pipeline_recorder.emit_stage(
            stage="extract_entities",
            stage_status="started",
            config={
                "batch_size": settings.entity_extraction_batch_size,
                "strict_mode": settings.entity_extraction_strict_mode,
                "run_id": str(_extraction_run_id),
            },
        )
    try:
        await deps.graph_service.start_extraction_run(
            organization_id=document.organization_id,
            document_id=document.id,
            run_id=_extraction_run_id,
            strategy="llm_extraction_v1",
        )
        _entity_result = await deps.entity_extraction_service.extract_from_chunks(
            chunks=_chunk_pairs,
            document_language=document.language,
            organization_id=str(document.organization_id),
            route=route,
            **combined_arguments(),
        )
        _merge_usage(usage, _entity_result)
        # R06-10: resolution reads per entity, then one write transaction per batch.
        _entity_writes = await collect_entity_writes(
            deps,
            document,
            _entity_result.entities,
            chunk_id_by_index=chunk_id_by_index,
            page_by_index=_page_by_index,
            extraction_run_id=_extraction_run_id,
            provenance=_provenance,
        )
        await write_entity_rows(deps, document.organization_id, _entity_writes)
        entity_count = len(_entity_result.entities)
        await deps.graph_service.finish_extraction_run(
            organization_id=document.organization_id,
            run_id=_extraction_run_id,
            status="completed",
            entity_count=entity_count,
        )
        if pipeline_recorder is not None:
            await pipeline_recorder.emit_stage(
                stage="extract_entities",
                stage_status="completed",
                outputs={
                    "entity_count": entity_count,
                    "batch_count": _entity_result.batch_count,
                    "validation_errors": _entity_result.validation_errors,
                    "llm_errors": _entity_result.llm_errors,
                    "total_chunks": _entity_result.total_chunks,
                },
            )
        deps.log_document_event(
            event="document.pipeline.stage",
            document_id=str(document.id),
            request_id=request_id,
            organization_id=resolved_organization_id,
            user_id=resolved_user_id,
            stage="extract_entities",
            stage_status="completed",
            entity_count=entity_count,
            batch_count=_entity_result.batch_count,
            validation_errors=_entity_result.validation_errors,
            llm_errors=_entity_result.llm_errors,
        )
    except Exception as _entity_exc:
        deps.log_document_event(
            event="document.pipeline.stage",
            document_id=str(document.id),
            request_id=request_id,
            organization_id=resolved_organization_id,
            user_id=resolved_user_id,
            stage="extract_entities",
            stage_status="failed",
            error_type=type(_entity_exc).__name__,
        )
        try:
            await deps.graph_service.finish_extraction_run(
                organization_id=document.organization_id,
                run_id=_extraction_run_id,
                status="failed",
                error=type(_entity_exc).__name__,
            )
        except Exception:
            pass
        if settings.entity_extraction_strict_mode:
            await deps.update_document_graph_status_async(
                document.id,
                status=GraphExtractionStatus.failed.value,
                run_id=graph_run_id,
            )
            raise DocumentPipelineTransientError(
                stage="extract_entities",
                code="ENTITY_EXTRACTION_FAILED",
                category="processing",
                message=f"Entity extraction failed: {type(_entity_exc).__name__}",
            ) from _entity_exc
        if pipeline_recorder is not None:
            await pipeline_recorder.emit_stage(
                stage="extract_entities",
                stage_status="failed",
                error_message=type(_entity_exc).__name__,
            )

    if (
        settings.feature_enable_relation_extraction
        and _entity_result is not None
        and _entity_result.entities
    ):
        _rel_run_id = uuid4()
        if pipeline_recorder is not None:
            await pipeline_recorder.emit_stage(
                stage="extract_relations",
                stage_status="started",
                config={
                    "batch_size": settings.relation_extraction_batch_size,
                    "strict_mode": settings.relation_extraction_strict_mode,
                    "confidence_threshold": settings.relation_confidence_threshold,
                    "review_mode": settings.relation_extraction_review_mode,
                    "run_id": str(_rel_run_id),
                },
            )
        try:
            _entity_name_to_id = {
                _item.name.lower().strip(): _item.entity_id for _item in _entity_result.entities
            }
            _entity_names_by_chunk: dict[int, list[str]] = {}
            for _item in _entity_result.entities:
                _entity_names_by_chunk.setdefault(_item.source_chunk_index, []).append(_item.name)

            _combined = getattr(_entity_result, "combined_relations", None)
            if _combined is not None:
                _rel_result = deps.relation_extraction_service.resolve_combined(
                    _combined,
                    entity_name_to_id=_entity_name_to_id,
                    organization_id=str(document.organization_id),
                )
            else:
                _rel_result = await deps.relation_extraction_service.extract_from_chunks(
                    chunks=_chunk_pairs,
                    entity_name_to_id=_entity_name_to_id,
                    entity_names_by_chunk=_entity_names_by_chunk,
                    organization_id=str(document.organization_id),
                    route=route,
                )
            _merge_usage(usage, _rel_result)
            await deps.graph_service.create_relations_with_evidence_batch(
                organization_id=document.organization_id,
                rows=relation_rows(
                    deps,
                    document,
                    _rel_result.relations,
                    chunk_id_by_index=chunk_id_by_index,
                    page_by_index=_page_by_index,
                    extraction_run_id=_rel_run_id,
                    provenance=_provenance,
                ),
            )
            relation_count = len(_rel_result.relations)
            deps.log_document_event(
                event="document.pipeline.stage",
                document_id=str(document.id),
                request_id=request_id,
                organization_id=resolved_organization_id,
                user_id=resolved_user_id,
                stage="extract_relations",
                stage_status="completed",
                relation_count=relation_count,
                batch_count=_rel_result.batch_count,
                validation_errors=_rel_result.validation_errors,
                llm_errors=_rel_result.llm_errors,
                skipped_unknown_entity=_rel_result.skipped_unknown_entity,
            )
            if pipeline_recorder is not None:
                await pipeline_recorder.emit_stage(
                    stage="extract_relations",
                    stage_status="completed",
                    outputs={
                        "relation_count": relation_count,
                        "batch_count": _rel_result.batch_count,
                        "validation_errors": _rel_result.validation_errors,
                        "llm_errors": _rel_result.llm_errors,
                        "skipped_unknown_entity": _rel_result.skipped_unknown_entity,
                    },
                )
        except Exception as _rel_exc:
            deps.log_document_event(
                event="document.pipeline.stage",
                document_id=str(document.id),
                request_id=request_id,
                organization_id=resolved_organization_id,
                user_id=resolved_user_id,
                stage="extract_relations",
                stage_status="failed",
                error_type=type(_rel_exc).__name__,
            )
            if settings.relation_extraction_strict_mode:
                await deps.update_document_graph_status_async(
                    document.id,
                    status=GraphExtractionStatus.failed.value,
                    run_id=graph_run_id,
                )
                raise DocumentPipelineTransientError(
                    stage="extract_relations",
                    code="RELATION_EXTRACTION_FAILED",
                    category="processing",
                    message=f"Relation extraction failed: {type(_rel_exc).__name__}",
                ) from _rel_exc
            if pipeline_recorder is not None:
                await pipeline_recorder.emit_stage(
                    stage="extract_relations",
                    stage_status="failed",
                    error_message=type(_rel_exc).__name__,
                )

    await deps.update_document_graph_status_async(
        document.id,
        status=GraphExtractionStatus.completed.value,
        run_id=graph_run_id,
    )
    return {"entity_count": entity_count, "relation_count": relation_count}
