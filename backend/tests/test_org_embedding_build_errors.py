"""Which organization build errors retry and which fail the generation (1.1.0, R11-08 review).

The errors come through the real write path: ``EmbeddingService`` on a fake provider and
``QdrantService`` on the in-memory Qdrant client, so the classification sees the exceptions
those layers really raise (``TransientEmbeddingError``, ``PermanentEmbeddingError``,
``UnexpectedResponse``, transport errors), not hand-made ones.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from ingestion_golden_support import ingestion_env  # noqa: F401  (fixture)
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
from test_org_embedding_generations import (
    ORG_MODEL,
    _request,
    _rows,
    vi,  # noqa: F401  (fixture)
)
from vector_index_support import VectorIndexEnv

from app.domains.ai.providers.errors import ProviderQuotaExceededError
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.documents.services.embedding_service import (
    PermanentEmbeddingError,
    TransientEmbeddingError,
)
from app.domains.vector_index.services.target_writer import TargetDimensionError
from app.workers import vector_index_tasks
from app.workers.base_task import PermanentTaskError, TransientTaskError

pytestmark = pytest.mark.isolation


def _fail_org_embeddings(
    env: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    """The provider raises ``exc`` for the organization's model (the platform model works)."""
    original = env.provider.embed

    async def embed(request: EmbeddingRequest) -> EmbeddingResponse:
        if request.model == ORG_MODEL:
            raise exc
        return await original(request)

    monkeypatch.setattr(env.provider, "embed", embed)


def _fail_upserts(env: VectorIndexEnv, monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    def upsert(**_: Any) -> None:
        raise exc

    monkeypatch.setattr(env.client, "upsert", upsert)


def _response(status: int) -> UnexpectedResponse:
    return UnexpectedResponse(status, "error", b"", httpx.Headers())


Arrange = Callable[[VectorIndexEnv, pytest.MonkeyPatch], None]

TRANSIENT: list[tuple[str, Arrange, type[BaseException]]] = [
    (
        "embedding_retries_exhausted",
        # Retry-After 0: the service retries without sleeping, then gives up.
        lambda env, mp: _fail_org_embeddings(
            env, mp, ProviderQuotaExceededError("limit", retry_after_seconds=0)
        ),
        TransientEmbeddingError,
    ),
    (
        "qdrant_503",
        lambda env, mp: _fail_upserts(env, mp, _response(503)),
        UnexpectedResponse,
    ),
    (
        "qdrant_429",
        lambda env, mp: _fail_upserts(env, mp, _response(429)),
        UnexpectedResponse,
    ),
    (
        "qdrant_response_handling",
        lambda env, mp: _fail_upserts(env, mp, ResponseHandlingException(ValueError("bad"))),
        ResponseHandlingException,
    ),
    (
        "qdrant_transport",
        lambda env, mp: _fail_upserts(env, mp, httpx.ConnectError("refused")),
        httpx.TransportError,
    ),
]

PERMANENT: list[tuple[str, Arrange, type[BaseException]]] = [
    (
        "embedding_permanent",
        lambda env, mp: _fail_org_embeddings(env, mp, ValueError("bad request")),
        PermanentEmbeddingError,
    ),
    (
        "dimension_mismatch",
        lambda env, mp: mp.setitem(env.provider.sizes, ORG_MODEL, 3),
        TargetDimensionError,
    ),
    (
        "qdrant_400",
        lambda env, mp: _fail_upserts(env, mp, _response(400)),
        UnexpectedResponse,
    ),
    (
        "qdrant_no_status",
        lambda env, mp: _fail_upserts(env, mp, UnexpectedResponse(None, "", b"", httpx.Headers())),
        UnexpectedResponse,
    ),
]


def _run(vi: VectorIndexEnv) -> tuple[Any, Any]:  # noqa: F811
    a1 = vi.seed_indexed("a1")
    row = _request(vi, a1, "gemini", ORG_MODEL)
    return a1, row


@pytest.mark.parametrize(("name", "arrange", "cause"), TRANSIENT, ids=[t[0] for t in TRANSIENT])
def test_transient_write_path_errors_retry(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    arrange: Arrange,
    cause: type[BaseException],
) -> None:
    a1, row = _run(vi)
    arrange(vi, monkeypatch)
    with pytest.raises(TransientTaskError) as caught:
        vector_index_tasks.build_org_embedding_index.run(
            organization_id=str(a1.organization_id), generation_id=str(row.id)
        )
    assert isinstance(caught.value.__cause__, cause)
    assert _rows(vi, a1.organization_id)[1].state == "building"


@pytest.mark.parametrize(("name", "arrange", "cause"), PERMANENT, ids=[t[0] for t in PERMANENT])
def test_permanent_write_path_errors_fail_the_generation(
    vi: VectorIndexEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    arrange: Arrange,
    cause: type[BaseException],
) -> None:
    a1, row = _run(vi)
    arrange(vi, monkeypatch)
    monkeypatch.setattr(
        vector_index_tasks.purge_org_embedding_index, "apply_async", lambda **_: None
    )
    with pytest.raises(PermanentTaskError) as caught:
        vector_index_tasks.build_org_embedding_index.run(
            organization_id=str(a1.organization_id), generation_id=str(row.id)
        )
    assert str(caught.value) == "embedding_failed"
    assert isinstance(caught.value.__cause__, cause)
    failed = _rows(vi, a1.organization_id)[1]
    assert (failed.state, failed.error_code) == ("failed", "embedding_failed")
