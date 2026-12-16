"""The questions a run on engine v2 evaluates: a pinned dataset version (R18-04).

A run pins the latest published version of its dataset and reads the questions from that
version's snapshot, so editing the dataset while or after the run does not change what it
measures. The version is chosen once (when the run is planned; ``dataset_version_id`` is
written with the plan) and every later delivery reads the same one. A run planned without
a version keeps reading the live questions on every later delivery (``planned_state``).

- A set that was never published runs only with ``allow_draft``; the run is marked
  (``draft``) and a quality gate refuses it. Its questions are the live ones.
- A version published before snapshots held questions (``snapshot_format`` missing) falls
  back to the live questions (``source = live_fallback``): publish again for a real snapshot.
- The questions are filtered by the run's ``split`` (default ``test``; a question without a
  split is a ``test`` question).

Problems that make the dataset unusable are returned as a safe ``rejection`` code; the run
fails with it at plan time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.dataset_snapshot import question_from_entry
from app.domains.evaluations.question_rules import effective_split, snapshot_questions
from app.models.enums import EvaluationDatasetStatus
from app.models.evaluation import EvaluationDatasetVersion, EvaluationQuestion, EvaluationSet
from app.workers.evaluation.config import SPLIT_ALL, EvaluationRunConfig

REJECT_NOT_PUBLISHED = "dataset_not_published"
REJECT_SNAPSHOT_UNAVAILABLE = "dataset_snapshot_unavailable"
SOURCE_SNAPSHOT = "snapshot"
SOURCE_LIVE = "live"
SOURCE_LIVE_FALLBACK = "live_fallback"


@dataclass
class PinnedDataset:
    """What the run measures: the questions after the split filter, and where they came from."""

    questions: list[EvaluationQuestion]
    version_id: UUID | None = None
    version_number: int | None = None
    draft: bool = False
    source: str = SOURCE_LIVE
    split: str = SPLIT_ALL
    excluded_by_split: int = 0
    rejection: str | None = None

    def state(self) -> dict[str, Any]:
        return {
            "dataset_version_id": str(self.version_id) if self.version_id else None,
            "dataset_version_number": self.version_number,
            "draft": self.draft,
            "source": self.source,
            "split": self.split,
            "question_count": len(self.questions),
            "excluded_by_split": self.excluded_by_split,
        }


def filter_split(
    questions: list[EvaluationQuestion], split: str
) -> tuple[list[EvaluationQuestion], int]:
    if split == SPLIT_ALL:
        return questions, 0
    kept = [question for question in questions if effective_split(question) == split]
    return kept, len(questions) - len(kept)


async def _live_ids(session: AsyncSession, evaluation_set_id: UUID) -> set[UUID]:
    result = await session.execute(
        select(EvaluationQuestion.id).where(
            EvaluationQuestion.evaluation_set_id == evaluation_set_id
        )
    )
    return set(result.scalars().all())


async def _version_for(
    session: AsyncSession, evaluation_set_id: UUID, pinned_version_id: UUID | None
) -> EvaluationDatasetVersion | None:
    query = select(EvaluationDatasetVersion).where(
        EvaluationDatasetVersion.evaluation_set_id == evaluation_set_id
    )
    if pinned_version_id is not None:
        query = query.where(EvaluationDatasetVersion.id == pinned_version_id)
    else:
        query = query.order_by(EvaluationDatasetVersion.version_number.desc())
    return (await session.execute(query.limit(1))).scalar_one_or_none()


async def resolve_pinned_dataset(
    session: AsyncSession,
    *,
    evaluation_set: EvaluationSet,
    run_config: EvaluationRunConfig,
    pinned_version_id: UUID | None,
    live_questions: list[EvaluationQuestion],
    planned_state: dict[str, Any] | None = None,
) -> PinnedDataset:
    """The pinned dataset of a run. ``pinned_version_id`` is the version recorded on the run
    (None before the plan); ``live_questions`` are the dataset's current questions.
    ``planned_state`` is the ``pinned`` state of an already planned run: a run planned
    without a version keeps reading the live questions, even when a version is published
    between two slices."""
    split = run_config.split
    resumed_live = planned_state is not None and pinned_version_id is None
    version = (
        None if resumed_live else await _version_for(session, evaluation_set.id, pinned_version_id)
    )
    if version is None:
        draft = evaluation_set.status == EvaluationDatasetStatus.draft.value
        if resumed_live and planned_state is not None:
            draft = bool(planned_state.get("draft", draft))
        elif draft and not run_config.allow_draft:
            return PinnedDataset(questions=[], split=split, rejection=REJECT_NOT_PUBLISHED)
        kept, excluded = filter_split(list(live_questions), split)
        return PinnedDataset(
            questions=kept, draft=draft, source=SOURCE_LIVE, split=split, excluded_by_split=excluded
        )
    pinned = PinnedDataset(
        questions=[],
        version_id=version.id,
        version_number=version.version_number,
        split=split,
    )
    entries = snapshot_questions(version.snapshot)
    if entries is None:
        kept, excluded = filter_split(list(live_questions), split)
        pinned.questions, pinned.excluded_by_split = kept, excluded
        pinned.source = SOURCE_LIVE_FALLBACK
        return pinned
    built = [question_from_entry(entry, evaluation_set.id) for entry in entries]
    questions = [question for question in built if question is not None]
    if len(questions) != len(built):
        pinned.rejection = REJECT_SNAPSHOT_UNAVAILABLE
        return pinned
    # Run items point at question rows: a version whose question was deleted since cannot run.
    # A run that is already planned keeps its items (they went with the deleted question).
    if pinned_version_id is None and {question.id for question in questions} - await _live_ids(
        session, evaluation_set.id
    ):
        pinned.rejection = REJECT_SNAPSHOT_UNAVAILABLE
        return pinned
    kept, excluded = filter_split(questions, split)
    pinned.questions, pinned.excluded_by_split = kept, excluded
    pinned.source = SOURCE_SNAPSHOT
    return pinned
