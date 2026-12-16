from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.evaluations.dataset_io import (
    parse_import_rows,
    parse_rule_fields,
    referenced_document_ids,
)
from app.domains.evaluations.question_rules import (
    SNAPSHOT_FORMAT,
    ExpectedSource,
    question_to_snapshot,
    sync_reference_fields,
)
from app.domains.evaluations.services.dataset_health import validate_questions
from app.models.enums import EvaluationDatasetStatus, EvaluationRunStatus
from app.models.evaluation import (
    EvaluationDatasetVersion,
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationSet,
)


class EvaluationRepository:
    async def create_evaluation_set(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        name: str,
        description: str | None = None,
        owner_id: UUID | None = None,
        scope: dict | None = None,
    ) -> EvaluationSet:
        evaluation_set = EvaluationSet(
            organization_id=organization_id,
            name=name,
            description=description,
            owner_id=owner_id,
            scope_json=scope or {},
        )
        session.add(evaluation_set)
        await session.flush()
        await session.refresh(evaluation_set)
        return evaluation_set

    async def get_evaluation_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
    ) -> EvaluationSet | None:
        result = await session.execute(
            select(EvaluationSet).where(
                EvaluationSet.id == evaluation_set_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_evaluation_set_by_id(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> EvaluationSet | None:
        result = await session.execute(
            select(EvaluationSet).where(EvaluationSet.id == evaluation_set_id)
        )
        return result.scalar_one_or_none()

    async def list_evaluation_sets(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[EvaluationSet]:
        result = await session.execute(
            select(EvaluationSet)
            .where(EvaluationSet.organization_id == organization_id)
            .order_by(EvaluationSet.created_at.desc(), EvaluationSet.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def count_evaluation_sets(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> int:
        result = await session.execute(
            select(func.count(EvaluationSet.id)).where(
                EvaluationSet.organization_id == organization_id
            )
        )
        return int(result.scalar_one())

    async def update_evaluation_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
        name: str | None = None,
        description: str | None = None,
        scope: dict | None = None,
    ) -> EvaluationSet | None:
        result = await session.execute(
            select(EvaluationSet).where(
                EvaluationSet.id == evaluation_set_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        evaluation_set = result.scalar_one_or_none()
        if evaluation_set is None:
            return None
        if name is not None:
            evaluation_set.name = name
        if description is not None:
            evaluation_set.description = description
        if scope is not None:
            evaluation_set.scope_json = scope
        await session.flush()
        await session.refresh(evaluation_set)
        return evaluation_set

    async def delete_evaluation_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
    ) -> bool:
        result = await session.execute(
            select(EvaluationSet).where(
                EvaluationSet.id == evaluation_set_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        evaluation_set = result.scalar_one_or_none()
        if evaluation_set is None:
            return False
        await session.delete(evaluation_set)
        await session.flush()
        return True

    async def publish_evaluation_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
        published_by_id: UUID | None,
    ) -> EvaluationSet | None:
        result = await session.execute(
            select(EvaluationSet).where(
                EvaluationSet.id == evaluation_set_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        evaluation_set = result.scalar_one_or_none()
        if evaluation_set is None:
            return None

        question_count = await self.count_evaluation_questions(
            session, evaluation_set_id=evaluation_set_id
        )

        next_version = evaluation_set.version + (
            0 if evaluation_set.status == EvaluationDatasetStatus.draft else 1
        )
        if evaluation_set.status == EvaluationDatasetStatus.draft:
            next_version = evaluation_set.version

        evaluation_set.status = EvaluationDatasetStatus.published.value
        evaluation_set.version = next_version

        # R18-04: the snapshot holds the questions, so a run pinned to this version measures
        # what was published, whatever is edited afterwards.
        snapshot = {
            "name": evaluation_set.name,
            "description": evaluation_set.description,
            "question_count": question_count,
            "snapshot_format": SNAPSHOT_FORMAT,
            "scope": dict(evaluation_set.scope_json or {}),
            "questions": [
                question_to_snapshot(question)
                for question in await self.list_all_evaluation_questions(
                    session, evaluation_set_id=evaluation_set_id
                )
            ],
        }
        dataset_version = EvaluationDatasetVersion(
            evaluation_set_id=evaluation_set_id,
            version_number=next_version,
            question_count=question_count,
            published_by_id=published_by_id,
            published_at=datetime.now(UTC),
            snapshot=snapshot,
        )
        session.add(dataset_version)
        await session.flush()
        await session.refresh(evaluation_set)
        return evaluation_set

    async def duplicate_evaluation_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
        new_name: str,
        owner_id: UUID | None = None,
    ) -> EvaluationSet | None:
        result = await session.execute(
            select(EvaluationSet).where(
                EvaluationSet.id == evaluation_set_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        source = result.scalar_one_or_none()
        if source is None:
            return None

        new_set = EvaluationSet(
            organization_id=organization_id,
            name=new_name,
            description=source.description,
            status=EvaluationDatasetStatus.draft.value,
            version=1,
            owner_id=owner_id,
            scope_json=dict(source.scope_json or {}),
        )
        session.add(new_set)
        await session.flush()

        questions_result = await session.execute(
            select(EvaluationQuestion)
            .where(EvaluationQuestion.evaluation_set_id == evaluation_set_id)
            .order_by(EvaluationQuestion.created_at.asc())
        )
        for question in questions_result.scalars().all():
            new_question = EvaluationQuestion(
                evaluation_set_id=new_set.id,
                question=question.question,
                expected_answer=question.expected_answer,
                expected_document_id=question.expected_document_id,
                expected_page_number=question.expected_page_number,
                difficulty=question.difficulty,
                metadata_json=dict(question.metadata_json or {}),
                expected_sources=question.expected_sources,
                expected_behavior=question.expected_behavior,
                required_facts=question.required_facts,
                forbidden_content=question.forbidden_content,
                weight=question.weight,
                split=question.split,
            )
            session.add(new_question)

        await session.flush()
        await session.refresh(new_set)
        return new_set

    async def create_evaluation_question(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        question: str,
        expected_answer: str | None = None,
        expected_document_id: UUID | None = None,
        expected_page_number: int | None = None,
        difficulty: str | None = None,
        owner_id: UUID | None = None,
        metadata: dict | None = None,
        question_language: str | None = None,
        expected_answer_language: str | None = None,
        source_language: str | None = None,
        translation_notes: str | None = None,
        rules: dict | None = None,
    ) -> EvaluationQuestion:
        evaluation_question = EvaluationQuestion(
            evaluation_set_id=evaluation_set_id,
            question=question,
            expected_answer=expected_answer,
            expected_document_id=expected_document_id,
            expected_page_number=expected_page_number,
            difficulty=difficulty,
            owner_id=owner_id,
            metadata_json=metadata or {},
            question_language=question_language,
            expected_answer_language=expected_answer_language,
            source_language=source_language,
            translation_notes=translation_notes,
        )
        self._apply_rules(
            evaluation_question,
            rules or {},
            legacy_touched=expected_document_id is not None or expected_page_number is not None,
        )
        session.add(evaluation_question)
        await session.flush()
        await session.refresh(evaluation_question)
        return evaluation_question

    @staticmethod
    def _apply_rules(question: EvaluationQuestion, rules: dict, *, legacy_touched: bool) -> None:
        """R18-04: the additive rule fields; references stay in step with the legacy pair."""
        for name in ("expected_behavior", "required_facts", "forbidden_content", "weight", "split"):
            if name in rules:
                setattr(question, name, rules[name])
        sources: list[ExpectedSource] | None = rules.get("expected_sources")
        sync_reference_fields(question, sources=sources, legacy_touched=legacy_touched)

    async def get_evaluation_question(
        self,
        session: AsyncSession,
        *,
        evaluation_question_id: UUID,
        evaluation_set_id: UUID,
    ) -> EvaluationQuestion | None:
        result = await session.execute(
            select(EvaluationQuestion).where(
                EvaluationQuestion.id == evaluation_question_id,
                EvaluationQuestion.evaluation_set_id == evaluation_set_id,
            )
        )
        return result.scalar_one_or_none()

    async def update_evaluation_question(
        self,
        session: AsyncSession,
        *,
        evaluation_question_id: UUID,
        evaluation_set_id: UUID,
        question: str | None = None,
        expected_answer: str | None = None,
        clear_expected_answer: bool = False,
        expected_document_id: UUID | None = None,
        clear_expected_document: bool = False,
        expected_page_number: int | None = None,
        clear_expected_page: bool = False,
        difficulty: str | None = None,
        clear_difficulty: bool = False,
        metadata: dict | None = None,
        question_language: str | None = None,
        expected_answer_language: str | None = None,
        source_language: str | None = None,
        translation_notes: str | None = None,
        rules: dict | None = None,
    ) -> EvaluationQuestion | None:
        result = await session.execute(
            select(EvaluationQuestion).where(
                EvaluationQuestion.id == evaluation_question_id,
                EvaluationQuestion.evaluation_set_id == evaluation_set_id,
            )
        )
        evaluation_question = result.scalar_one_or_none()
        if evaluation_question is None:
            return None
        if question is not None:
            evaluation_question.question = question
        if clear_expected_answer:
            evaluation_question.expected_answer = None
        elif expected_answer is not None:
            evaluation_question.expected_answer = expected_answer
        if clear_expected_document:
            evaluation_question.expected_document_id = None
        elif expected_document_id is not None:
            evaluation_question.expected_document_id = expected_document_id
        if clear_expected_page:
            evaluation_question.expected_page_number = None
        elif expected_page_number is not None:
            evaluation_question.expected_page_number = expected_page_number
        if clear_difficulty:
            evaluation_question.difficulty = None
        elif difficulty is not None:
            evaluation_question.difficulty = difficulty
        if metadata is not None:
            evaluation_question.metadata_json = metadata
        if question_language is not None:
            evaluation_question.question_language = question_language
        if expected_answer_language is not None:
            evaluation_question.expected_answer_language = expected_answer_language
        if source_language is not None:
            evaluation_question.source_language = source_language
        if translation_notes is not None:
            evaluation_question.translation_notes = translation_notes
        self._apply_rules(
            evaluation_question,
            rules or {},
            legacy_touched=(
                clear_expected_document
                or expected_document_id is not None
                or clear_expected_page
                or expected_page_number is not None
            ),
        )
        await session.flush()
        await session.refresh(evaluation_question)
        return evaluation_question

    async def delete_evaluation_question(
        self,
        session: AsyncSession,
        *,
        evaluation_question_id: UUID,
        evaluation_set_id: UUID,
    ) -> bool:
        result = await session.execute(
            select(EvaluationQuestion).where(
                EvaluationQuestion.id == evaluation_question_id,
                EvaluationQuestion.evaluation_set_id == evaluation_set_id,
            )
        )
        evaluation_question = result.scalar_one_or_none()
        if evaluation_question is None:
            return False
        await session.delete(evaluation_question)
        await session.flush()
        return True

    async def list_evaluation_questions(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        limit: int = 20,
        offset: int = 0,
        question_language: str | None = None,
    ) -> list[EvaluationQuestion]:
        query = select(EvaluationQuestion).where(
            EvaluationQuestion.evaluation_set_id == evaluation_set_id
        )
        if question_language is not None:
            query = query.where(EvaluationQuestion.question_language == question_language)
        query = query.order_by(EvaluationQuestion.created_at.asc()).offset(offset).limit(limit)
        result = await session.execute(query)
        return list(result.scalars().all())

    async def list_all_evaluation_questions(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> list[EvaluationQuestion]:
        result = await session.execute(
            select(EvaluationQuestion)
            .where(EvaluationQuestion.evaluation_set_id == evaluation_set_id)
            .order_by(EvaluationQuestion.created_at.asc())
        )
        return list(result.scalars().all())

    async def count_evaluation_questions(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        question_language: str | None = None,
    ) -> int:
        query = select(func.count(EvaluationQuestion.id)).where(
            EvaluationQuestion.evaluation_set_id == evaluation_set_id
        )
        if question_language is not None:
            query = query.where(EvaluationQuestion.question_language == question_language)
        result = await session.execute(query)
        return int(result.scalar_one())

    async def count_evaluation_questions_by_set(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        evaluation_set_ids: list[UUID],
    ) -> dict[UUID, int]:
        """Question counts for many evaluation sets in one grouped query (R04-03).

        Only sets of ``organization_id`` are counted; sets without questions are absent.
        """
        if not evaluation_set_ids:
            return {}
        result = await session.execute(
            select(EvaluationQuestion.evaluation_set_id, func.count(EvaluationQuestion.id))
            .join(EvaluationSet, EvaluationSet.id == EvaluationQuestion.evaluation_set_id)
            .where(
                EvaluationQuestion.evaluation_set_id.in_(evaluation_set_ids),
                EvaluationSet.organization_id == organization_id,
            )
            .group_by(EvaluationQuestion.evaluation_set_id)
        )
        return {row[0]: int(row[1]) for row in result.all()}

    async def get_existing_question_texts(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> set[str]:
        result = await session.execute(
            select(EvaluationQuestion.question).where(
                EvaluationQuestion.evaluation_set_id == evaluation_set_id
            )
        )
        return {row[0].strip().lower() for row in result.all()}

    async def bulk_import_questions(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        raw_data: str,
        fmt: str,
        skip_duplicates: bool,
        allowed_document_ids: set[UUID] | None = None,
    ) -> tuple[int, int, list[str]]:
        rows, errors = parse_import_rows(raw_data, fmt)
        if fmt == "json" and errors:
            return 0, 0, errors

        existing_texts: set[str] = set()
        if skip_duplicates:
            existing_texts = await self.get_existing_question_texts(
                session, evaluation_set_id=evaluation_set_id
            )

        imported = 0
        skipped = 0
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(f"Row {idx + 1}: expected an object")
                continue
            question_text = str(row.get("question", "")).strip()
            if not question_text:
                errors.append(f"Row {idx + 1}: question is required")
                continue

            if skip_duplicates and question_text.lower() in existing_texts:
                skipped += 1
                continue

            raw_answer = row.get("expected_answer") or row.get("answer")
            expected_answer = str(raw_answer).strip() if raw_answer else None

            raw_page = row.get("expected_page_number") or row.get("page")
            expected_page: int | None = None
            if raw_page:
                try:
                    expected_page = int(str(raw_page).strip())
                    if expected_page < 1:
                        expected_page = None
                except (ValueError, TypeError):
                    pass

            raw_difficulty = row.get("difficulty")
            difficulty: str | None = None
            if raw_difficulty and str(raw_difficulty).strip().lower() in {"easy", "medium", "hard"}:
                difficulty = str(raw_difficulty).strip().lower()

            raw_tags = row.get("tags")
            tags: list[str] = []
            if isinstance(raw_tags, list):
                tags = [t.strip() for t in raw_tags if isinstance(t, str) and t.strip()]
            elif raw_tags:
                tags = [t.strip() for t in str(raw_tags).split(",") if t.strip()]

            rules, problems = parse_rule_fields(row)
            unknown = [
                document_id
                for document_id in referenced_document_ids(rules)
                if document_id not in (allowed_document_ids or set())
            ]
            if unknown:
                problems.append("expected document not found")
            if problems:
                errors.append(f"Row {idx + 1}: {'; '.join(problems)}")
                continue

            eq = EvaluationQuestion(
                evaluation_set_id=evaluation_set_id,
                question=question_text,
                expected_answer=expected_answer,
                expected_page_number=expected_page,
                difficulty=difficulty,
                metadata_json={"tags": tags} if tags else {},
                expected_document_id=rules.get("expected_document_id"),
            )
            self._apply_rules(
                eq,
                rules,
                legacy_touched=eq.expected_document_id is not None or expected_page is not None,
            )
            session.add(eq)
            existing_texts.add(question_text.lower())
            imported += 1

        if imported > 0:
            await session.flush()

        return imported, skipped, errors

    async def list_dataset_versions(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> list[EvaluationDatasetVersion]:
        result = await session.execute(
            select(EvaluationDatasetVersion)
            .where(EvaluationDatasetVersion.evaluation_set_id == evaluation_set_id)
            .order_by(EvaluationDatasetVersion.version_number.desc())
        )
        return list(result.scalars().all())

    async def validate_dataset(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        organization_id: UUID,
        principal: AuthenticatedPrincipal | None = None,
    ) -> list[dict]:
        # R18-04: one implementation for this endpoint and the plan step of a run.
        questions = await self.list_all_evaluation_questions(
            session, evaluation_set_id=evaluation_set_id
        )
        return await validate_questions(
            session, organization_id=organization_id, questions=questions, principal=principal
        )

    async def create_evaluation_run(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
        status: str = EvaluationRunStatus.queued.value,
        config: dict | None = None,
        prompt_template_version_id: UUID | None = None,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        organization_id: UUID | None = None,
    ) -> EvaluationRun:
        if organization_id is None:
            # R18-01: callers that only know the dataset still write the tenant column.
            organization_id = (
                await session.execute(
                    select(EvaluationSet.organization_id).where(
                        EvaluationSet.id == evaluation_set_id
                    )
                )
            ).scalar_one_or_none()
        evaluation_run = EvaluationRun(
            organization_id=organization_id,
            evaluation_set_id=evaluation_set_id,
            status=status,
            config=config or {},
            prompt_template_version_id=prompt_template_version_id,
            started_at=started_at,
            completed_at=completed_at,
        )
        session.add(evaluation_run)
        await session.flush()
        await session.refresh(evaluation_run)
        return evaluation_run

    async def count_active_runs_for_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> int:
        result = await session.execute(
            select(func.count(EvaluationRun.id)).where(
                EvaluationRun.evaluation_set_id == evaluation_set_id,
                EvaluationRun.status.in_(
                    [EvaluationRunStatus.queued.value, EvaluationRunStatus.running.value]
                ),
            )
        )
        return int(result.scalar_one())

    async def get_evaluation_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
    ) -> EvaluationRun | None:
        result = await session.execute(
            select(EvaluationRun).where(EvaluationRun.id == evaluation_run_id)
        )
        return result.scalar_one_or_none()

    async def get_evaluation_run_for_organization(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        organization_id: UUID,
    ) -> EvaluationRun | None:
        result = await session.execute(
            select(EvaluationRun)
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.evaluation_set_id)
            .where(
                EvaluationRun.id == evaluation_run_id,
                EvaluationSet.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    async def update_evaluation_run_status(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        status: str,
        mark_started: bool = False,
        mark_completed: bool = False,
    ) -> EvaluationRun | None:
        result = await session.execute(
            select(EvaluationRun).where(EvaluationRun.id == evaluation_run_id)
        )
        evaluation_run = result.scalar_one_or_none()
        if evaluation_run is None:
            return None

        evaluation_run.status = status
        if mark_started and evaluation_run.started_at is None:
            evaluation_run.started_at = datetime.now(UTC)
        if mark_completed:
            evaluation_run.completed_at = datetime.now(UTC)

        await session.flush()
        await session.refresh(evaluation_run)
        return evaluation_run

    async def update_evaluation_run_config(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        config_patch: dict[str, object],
    ) -> EvaluationRun | None:
        result = await session.execute(
            select(EvaluationRun).where(EvaluationRun.id == evaluation_run_id)
        )
        evaluation_run = result.scalar_one_or_none()
        if evaluation_run is None:
            return None

        current_config = evaluation_run.config if isinstance(evaluation_run.config, dict) else {}
        merged_config = dict(current_config)
        merged_config.update(config_patch)
        evaluation_run.config = merged_config
        # R18-01: the summary has its own column; ``config.metrics_summary`` stays for one
        # release because the API, the gates and the frontend still read it there.
        metrics_summary = config_patch.get("metrics_summary")
        if isinstance(metrics_summary, dict):
            evaluation_run.summary = dict(metrics_summary)
        await session.flush()
        await session.refresh(evaluation_run)
        return evaluation_run

    async def create_evaluation_result(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        evaluation_question_id: UUID,
        generated_answer: str | None = None,
        retrieval_score: float | None = None,
        faithfulness_score: float | None = None,
        citation_accuracy_score: float | None = None,
        answer_relevance_score: float | None = None,
        latency_ms: int | None = None,
        details: dict | None = None,
        organization_id: UUID | None = None,
    ) -> EvaluationResult:
        if organization_id is None:
            organization_id = (
                await session.execute(
                    select(EvaluationRun.organization_id).where(
                        EvaluationRun.id == evaluation_run_id
                    )
                )
            ).scalar_one_or_none()
        evaluation_result = EvaluationResult(
            organization_id=organization_id,
            evaluation_run_id=evaluation_run_id,
            evaluation_question_id=evaluation_question_id,
            generated_answer=generated_answer,
            retrieval_score=retrieval_score,
            faithfulness_score=faithfulness_score,
            citation_accuracy_score=citation_accuracy_score,
            answer_relevance_score=answer_relevance_score,
            latency_ms=latency_ms,
            details=details or {},
        )
        session.add(evaluation_result)
        await session.flush()
        await session.refresh(evaluation_result)
        return evaluation_result

    async def list_evaluation_results_for_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[tuple[EvaluationResult, EvaluationQuestion]]:
        result = await session.execute(
            select(EvaluationResult, EvaluationQuestion)
            .join(
                EvaluationQuestion, EvaluationQuestion.id == EvaluationResult.evaluation_question_id
            )
            .where(EvaluationResult.evaluation_run_id == evaluation_run_id)
            .order_by(EvaluationResult.created_at.asc(), EvaluationResult.id.asc())
            .offset(offset)
            .limit(limit)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def count_evaluation_results_for_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
    ) -> int:
        result = await session.execute(
            select(func.count(EvaluationResult.id)).where(
                EvaluationResult.evaluation_run_id == evaluation_run_id
            )
        )
        return int(result.scalar_one())

    async def delete_evaluation_results_for_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
    ) -> int:
        result = await session.execute(
            delete(EvaluationResult).where(EvaluationResult.evaluation_run_id == evaluation_run_id)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_evaluation_runs_for_organization(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        evaluation_set_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EvaluationRun]:
        query = (
            select(EvaluationRun)
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.evaluation_set_id)
            .where(EvaluationSet.organization_id == organization_id)
        )
        if evaluation_set_id is not None:
            query = query.where(EvaluationRun.evaluation_set_id == evaluation_set_id)
        if status_filter is not None:
            query = query.where(EvaluationRun.status == status_filter)
        query = query.order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc())
        query = query.offset(offset).limit(limit)
        result = await session.execute(query)
        return list(result.scalars().all())

    async def count_evaluation_runs_for_organization(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        evaluation_set_id: UUID | None = None,
        status_filter: str | None = None,
    ) -> int:
        query = (
            select(func.count(EvaluationRun.id))
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.evaluation_set_id)
            .where(EvaluationSet.organization_id == organization_id)
        )
        if evaluation_set_id is not None:
            query = query.where(EvaluationRun.evaluation_set_id == evaluation_set_id)
        if status_filter is not None:
            query = query.where(EvaluationRun.status == status_filter)
        result = await session.execute(query)
        return int(result.scalar_one())

    async def list_runs_by_provider_profile_for_org(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        evaluation_set_id: UUID | None = None,
        limit: int = 200,
    ) -> list[EvaluationRun]:
        """Return completed runs grouped usable for profile-comparison reports."""
        query = (
            select(EvaluationRun)
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.evaluation_set_id)
            .where(
                EvaluationSet.organization_id == organization_id,
                EvaluationRun.status == "completed",
                EvaluationRun.provider_profile.isnot(None),
            )
        )
        if evaluation_set_id is not None:
            query = query.where(EvaluationRun.evaluation_set_id == evaluation_set_id)
        query = query.order_by(EvaluationRun.completed_at.desc()).limit(limit)
        result = await session.execute(query)
        return list(result.scalars().all())

    async def list_all_evaluation_results_for_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
    ) -> list[tuple[EvaluationResult, EvaluationQuestion]]:
        result = await session.execute(
            select(EvaluationResult, EvaluationQuestion)
            .join(
                EvaluationQuestion,
                EvaluationQuestion.id == EvaluationResult.evaluation_question_id,
            )
            .where(EvaluationResult.evaluation_run_id == evaluation_run_id)
            .order_by(EvaluationResult.created_at.asc(), EvaluationResult.id.asc())
        )
        return [(row[0], row[1]) for row in result.all()]

    async def get_language_coverage_for_set(
        self,
        session: AsyncSession,
        *,
        evaluation_set_id: UUID,
    ) -> list[dict]:
        """Return per-language question counts for an evaluation set.

        Rows have keys: language, question_count, has_expected_answer_count.
        The caller receives a separate unlabelled_count for questions with
        question_language IS NULL.
        """
        result = await session.execute(
            select(
                EvaluationQuestion.question_language,
                func.count(EvaluationQuestion.id).label("question_count"),
                func.count(EvaluationQuestion.expected_answer).label("has_expected_answer_count"),
            )
            .where(EvaluationQuestion.evaluation_set_id == evaluation_set_id)
            .group_by(EvaluationQuestion.question_language)
        )
        rows = result.all()
        return [
            {
                "language": row[0],
                "question_count": int(row[1]),
                "has_expected_answer_count": int(row[2]),
            }
            for row in rows
        ]

    async def get_results_with_questions_for_run(
        self,
        session: AsyncSession,
        *,
        evaluation_run_id: UUID,
        question_language: str | None = None,
    ) -> list[tuple[EvaluationResult, EvaluationQuestion]]:
        """Fetch all results joined with questions for a run, with optional language filter."""
        query = (
            select(EvaluationResult, EvaluationQuestion)
            .join(
                EvaluationQuestion,
                EvaluationQuestion.id == EvaluationResult.evaluation_question_id,
            )
            .where(EvaluationResult.evaluation_run_id == evaluation_run_id)
        )
        if question_language is not None:
            query = query.where(EvaluationQuestion.question_language == question_language)
        query = query.order_by(EvaluationResult.created_at.asc(), EvaluationResult.id.asc())
        result = await session.execute(query)
        return [(row[0], row[1]) for row in result.all()]
