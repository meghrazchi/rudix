"""Celery hands the failure handler a pickled copy of the exception. A pipeline error that does
not survive this reaches the user as an unknown, final error."""

from __future__ import annotations

import pickle

import pytest
from celery.utils.serialization import get_pickleable_exception

from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.ingestion.errors import (
    DocumentPipelinePermanentError,
    DocumentPipelineTransientError,
)
from app.workers.ingestion.task_base import details_from_exception


@pytest.mark.parametrize(
    ("error_class", "base", "retryable"),
    [
        (DocumentPipelineTransientError, TransientTaskError, True),
        (DocumentPipelinePermanentError, PermanentTaskError, False),
    ],
)
def test_a_pipeline_error_keeps_its_details_through_celery(
    error_class: type[DocumentPipelineTransientError] | type[DocumentPipelinePermanentError],
    base: type[Exception],
    retryable: bool,
) -> None:
    error = error_class(
        stage="extract",
        code="PAGE_WORKER_LOST",
        category="processing",
        message="The process of page 2 ended twice (crashed)",
    )

    copy = pickle.loads(pickle.dumps(get_pickleable_exception(error)))

    assert type(copy) is error_class and isinstance(copy, base)
    assert str(copy) == str(error)
    assert copy.error_details == error.error_details
    details = details_from_exception(copy)
    assert details["code"] == "PAGE_WORKER_LOST" and details["stage"] == "extract"
    assert details["retryable"] is retryable
