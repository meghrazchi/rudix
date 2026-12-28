"""Coverage round 2 for document_intelligence_tools and document_access (no DB)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.config import settings
from app.domains.agents.services import document_access as access
from app.domains.agents.services import document_intelligence_tools as tools
from app.domains.chat.services.llm_service import (
    PermanentLLMServiceError,
    TransientLLMServiceError,
)
from app.models.enums import DocumentStatus
from tests.ai_content_support import stub_ai_restriction


@pytest.fixture(autouse=True)
def _no_restrictions(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_ai_restriction(monkeypatch)


ORG = uuid4()
DOC_A = uuid4()
DOC_B = uuid4()


def _principal(
    roles: list[str] | None = None, org: str | None = str(ORG), user_id: str | None = None
) -> Any:
    return AuthenticatedPrincipal(
        user_id=user_id or str(uuid4()),
        organization_id=org,
        email=None,
        roles=roles or ["admin"],
        auth_provider="app",
    )


def _call(**arguments: Any) -> Any:
    return SimpleNamespace(arguments=arguments)


def _service(**kwargs: Any) -> tools.DocumentIntelligenceToolService:
    @asynccontextmanager
    async def _scope() -> Any:
        yield object()

    return tools.DocumentIntelligenceToolService(session_factory=_scope, **kwargs)  # type: ignore[arg-type]


# ---- module helpers -------------------------------------------------------------------------


def test_helper_functions() -> None:
    assert tools._chunk_preview_text("a  b") == "a b"
    assert tools._chunk_preview_text("x" * 20, max_length=5) == "xxxx…"
    assert tools._ensure_iso(None) is None
    assert tools._ensure_iso(7) == "7"
    assert tools._category_from_score(None) is None
    assert tools._category_from_score(1.0) == "high"
    assert tools._category_from_score(settings.confidence_medium_threshold) == "medium"
    assert tools._category_from_score(0.0) == "low"

    assert tools._safe_document_error(SimpleNamespace(error_message=None)) == (None, None)
    assert tools._safe_document_error(SimpleNamespace(error_message="boom")) == (
        "Processing failed",
        None,
    )
    encoded = 'RUDIX_ERR_V1::{"stage": "extract", "code": "E1", "message": "Bad PDF"}'
    message, details = tools._safe_document_error(SimpleNamespace(error_message=encoded))
    assert message == "Bad PDF"
    assert details is not None
    assert tools._safe_document_error(SimpleNamespace(error_message="RUDIX_ERR_V1::{bad")) == (
        "Processing failed",
        None,
    )


def test_coerce_helpers() -> None:
    with pytest.raises(ValueError, match="must be a string"):
        tools._coerce_non_empty_string(3, field_name="f")
    with pytest.raises(ValueError, match="must not be empty"):
        tools._coerce_non_empty_string("  ", field_name="f")
    assert tools._coerce_optional_string(None, field_name="f") is None
    assert tools._coerce_optional_string("  ", field_name="f") is None
    with pytest.raises(ValueError, match="must be a string"):
        tools._coerce_optional_string(1, field_name="f")

    def run(value: Any) -> int:
        return tools._coerce_int(value, field_name="n", default=5, minimum=1, maximum=9)

    assert run(None) == 5
    assert run(4) == 4
    assert run(" 6 ") == 6
    for bad in (True, "x", " ", 1.5):
        with pytest.raises(ValueError, match="must be an integer"):
            run(bad)
    with pytest.raises(ValueError, match="between 1 and 9"):
        run(10)

    assert tools._coerce_bool(None, field_name="b", default=True) is True
    assert tools._coerce_bool(False, field_name="b", default=True) is False
    assert tools._coerce_bool(" YES ", field_name="b", default=False) is True
    assert tools._coerce_bool("off", field_name="b", default=True) is False
    for bad in ("maybe", 1):
        with pytest.raises(ValueError, match="must be a boolean"):
            tools._coerce_bool(bad, field_name="b", default=True)


def test_to_retrieved_chunk_copies_candidate_fields() -> None:
    candidate = SimpleNamespace(
        document_id=DOC_A,
        chunk_id=DOC_B,
        filename="f.pdf",
        page_number=3,
        text="t",
        similarity_score=0.4,
    )
    chunk = tools._to_retrieved_chunk(candidate)  # type: ignore[arg-type]
    assert (chunk.document_id, chunk.chunk_id, chunk.page_number) == (DOC_A, DOC_B, 3)
    assert chunk.rerank_score is None


# ---- search_documents validation ------------------------------------------------------------


async def test_search_documents_rejects_invalid_filters() -> None:
    service = _service()
    principal = _principal()
    with pytest.raises(ValueError, match="status must be one of"):
        await service.search_documents(_call(status="bogus"), principal)
    with pytest.raises(ValueError, match="sort_order must be one of"):
        await service.search_documents(_call(sort_order="sideways"), principal)
    with pytest.raises(ValueError, match="sort_by must be one of"):
        await service.search_documents(_call(sort_by="nope"), principal)


# ---- principal + id parsing -----------------------------------------------------------------


def test_organization_uuid_and_document_id_parsing() -> None:
    service = _service()
    assert service._organization_uuid(_principal()) == ORG
    with pytest.raises(AuthorizationError, match="No active organization"):
        service._organization_uuid(_principal(org=None))
    with pytest.raises(AuthorizationError, match="invalid"):
        service._organization_uuid(_principal(org="not-a-uuid"))
    assert service._parse_document_id(str(DOC_A), field_name="document_id") == DOC_A
    with pytest.raises(ValueError, match="valid UUID"):
        service._parse_document_id("nope", field_name="document_id")


async def test_resolve_accessible_document_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    principal = _principal()
    docs = {
        DOC_A: SimpleNamespace(status=DocumentStatus.indexed.value),
        DOC_B: SimpleNamespace(status=DocumentStatus.processing.value),
    }
    seen: list[tuple[UUID, Action]] = []

    async def _get(**kwargs: Any) -> Any:
        seen.append((kwargs["document_id"], kwargs["action"]))
        return docs[kwargs["document_id"]]

    monkeypatch.setattr(service, "_get_accessible_document", _get)
    assert (
        await service._resolve_accessible_document_ids(
            document_ids=None, principal=principal, require_indexed=True
        )
        == []
    )
    with pytest.raises(ValueError, match="array of UUID strings"):
        await service._resolve_accessible_document_ids(
            document_ids="x", principal=principal, require_indexed=True
        )
    resolved = await service._resolve_accessible_document_ids(
        document_ids=[str(DOC_A), str(DOC_A)], principal=principal, require_indexed=True
    )
    assert resolved == [DOC_A]
    assert seen == [(DOC_A, Action.cite)]
    with pytest.raises(AuthorizationError, match="not indexed"):
        await service._resolve_accessible_document_ids(
            document_ids=[str(DOC_B)], principal=principal, require_indexed=True
        )
    assert await service._resolve_accessible_document_ids(
        document_ids=[str(DOC_B)], principal=principal, require_indexed=False
    ) == [DOC_B]


async def test_get_accessible_document_denies_missing_and_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = SimpleNamespace(id=DOC_A)

    class _Repo:
        result: Any = None

        async def get_document(self, session: Any, **_: Any) -> Any:
            return self.result

    repo = _Repo()
    service = _service(document_repository=repo)  # type: ignore[arg-type]
    allowed = {"value": True}

    async def _authorized(session: Any, **_: Any) -> bool:
        return allowed["value"]

    monkeypatch.setattr(tools, "is_document_authorized", _authorized)
    kwargs = {
        "session": object(),
        "organization_id": ORG,
        "document_id": DOC_A,
        "principal": _principal(),
    }
    with pytest.raises(AuthorizationError, match="not found or inaccessible"):
        await service._get_accessible_document(**kwargs)
    repo.result = document
    assert await service._get_accessible_document(**kwargs) is document
    allowed["value"] = False
    with pytest.raises(AuthorizationError):
        await service._get_accessible_document(**kwargs)


# ---- summarize / compare --------------------------------------------------------------------


def _grounded_result() -> dict[str, Any]:
    return {
        "response": "answer",
        "not_found": False,
        "confidence": {"score": 0.9},
        "citations": [{"chunk_id": "c"}],
        "debug": {"k": 1},
    }


async def test_summarize_document_wraps_grounded_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    captured: dict[str, Any] = {}

    async def _get(**kwargs: Any) -> Any:
        captured["action"] = kwargs["action"]
        return SimpleNamespace(filename="Handbook.pdf")

    async def _grounded(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return _grounded_result()

    monkeypatch.setattr(service, "_get_accessible_document", _get)
    monkeypatch.setattr(service, "_run_grounded_answer", _grounded)
    result = await service.summarize_document(
        _call(document_id=str(DOC_A), top_k=2, rerank="false"), _principal()
    )
    assert result["summary"] == "answer"
    assert result["document_id"] == str(DOC_A)
    assert captured["action"] is Action.cite
    assert captured["document_ids"] == [DOC_A]
    assert captured["top_k"] == 2
    assert captured["rerank"] is False
    assert "Handbook.pdf" in captured["question"]
    with pytest.raises(ValueError, match="valid UUID"):
        await service.summarize_document(_call(document_id="bad"), _principal())


async def test_compare_documents_requires_two_and_builds_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    captured: dict[str, Any] = {}

    async def _resolve(**kwargs: Any) -> list[UUID]:
        return [UUID(i) for i in kwargs["document_ids"]]

    async def _get(**kwargs: Any) -> Any:
        return SimpleNamespace(filename=f"{kwargs['document_id']}.pdf")

    async def _grounded(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return _grounded_result()

    monkeypatch.setattr(service, "_resolve_accessible_document_ids", _resolve)
    monkeypatch.setattr(service, "_get_accessible_document", _get)
    monkeypatch.setattr(service, "_run_grounded_answer", _grounded)

    with pytest.raises(ValueError, match="at least two"):
        await service.compare_documents(_call(document_ids=[str(DOC_A)]), _principal())

    result = await service.compare_documents(
        _call(document_ids=[str(DOC_A), str(DOC_B)], question="  Which is newer? "), _principal()
    )
    assert result["document_ids"] == [str(DOC_A), str(DOC_B)]
    assert result["filenames"] == [f"{DOC_A}.pdf", f"{DOC_B}.pdf"]
    assert result["comparison"] == "answer"
    assert captured["question"] == "Which is newer?"

    await service.compare_documents(_call(document_ids=[str(DOC_A), str(DOC_B)]), _principal())
    assert captured["question"].startswith("Compare these documents.")


# ---- qdrant + rerank ------------------------------------------------------------------------


def test_resolve_qdrant_client_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    monkeypatch.setattr(tools.qdrant_module, "qdrant_client", None)
    monkeypatch.setattr(tools.qdrant_module, "init_qdrant", lambda: None)
    with pytest.raises(RuntimeError, match="not initialized"):
        service._resolve_qdrant_client()

    sentinel = object()

    def _init() -> None:
        tools.qdrant_module.qdrant_client = sentinel

    monkeypatch.setattr(tools.qdrant_module, "init_qdrant", _init)
    assert service._resolve_qdrant_client() is sentinel
    assert service._resolve_qdrant_client() is sentinel  # cached on the instance


_RERANK_DIAGNOSTICS = SimpleNamespace(
    prompt_tokens=100, completion_tokens=20, approximate_cost_usd=Decimal("0.25")
)


async def test_rerank_chunks_branches() -> None:
    chunk = tools._RetrievedChunk(
        document_id=DOC_A,
        chunk_id=DOC_B,
        filename="f",
        page_number=1,
        text="t",
        similarity_score=0.5,
    )

    class _Rerank:
        candidate_count = 4

        async def rerank(self, **_: Any) -> Any:
            ghost = SimpleNamespace(key="ghost", rerank_score=1.0, rerank_rank=1)
            real = SimpleNamespace(key=str(DOC_B), rerank_score=0.8, rerank_rank=2)
            return SimpleNamespace(candidates=[ghost, real], diagnostics=_RERANK_DIAGNOSTICS)

    service = _service(rerank_service=_Rerank())  # type: ignore[arg-type]
    assert await service._rerank_chunks(query="q", chunks=[], enabled=True, final_top_k=2) == []
    assert (
        await service._rerank_chunks(query="q", chunks=[chunk], enabled=True, final_top_k=0) == []
    )
    selected = await service._rerank_chunks(query="q", chunks=[chunk], enabled=True, final_top_k=2)
    assert len(selected) == 1
    assert selected[0].rerank_score == 0.8
    assert selected[0].rerank_rank == 2
    sink: list[Any] = []
    await service._rerank_chunks(
        query="q", chunks=[chunk], enabled=True, final_top_k=2, diagnostics_out=sink
    )
    assert sink == [_RERANK_DIAGNOSTICS]


# ---- grounded answer ------------------------------------------------------------------------


class _Retrieval:
    def __init__(self, similarity: float) -> None:
        self.similarity = similarity

    async def embed_and_retrieve(self, **_: Any) -> Any:
        return SimpleNamespace(
            embedding_prompt_tokens=10,
            embedding_model="emb",
            candidates=[
                SimpleNamespace(
                    document_id=DOC_A,
                    chunk_id=DOC_B,
                    filename="f.pdf",
                    page_number=1,
                    text="chunk text",
                    similarity_score=self.similarity,
                )
            ],
        )


class _Llm:
    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error

    async def generate_answer(self, **_: Any) -> Any:
        if self.error is not None:
            raise self.error
        return self.result


def _llm_result(answer: str, *, not_found: bool = False) -> Any:
    return SimpleNamespace(
        answer=answer,
        not_found=not_found,
        citations=[],
        model_name="m",
        provider_key="p",
        prompt_tokens=3,
        completion_tokens=2,
        total_tokens=5,
        approximate_cost_usd=0.0,
        source_marks=None,
    )


def _grounded_service(
    monkeypatch: pytest.MonkeyPatch, *, similarity: float, llm: _Llm | None = None
) -> tools.DocumentIntelligenceToolService:
    async def _profile(*_: Any, **__: Any) -> Any:
        raise RuntimeError("profile lookup failed")

    monkeypatch.setattr(tools, "resolve_task_profile_cached", _profile)
    return _service(
        query_retrieval_service=_Retrieval(similarity),  # type: ignore[arg-type]
        llm_service=llm,  # type: ignore[arg-type]
    )


async def test_grounded_answer_not_found_when_confidence_is_low(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _grounded_service(monkeypatch, similarity=0.0)
    result = await service._run_grounded_answer(
        question="q", principal=_principal(), document_ids=[DOC_A], top_k=2, rerank=False
    )
    assert result["not_found"] is True
    assert result["response"] == tools._NOT_FOUND_RESPONSE
    assert result["citations"] == []
    assert result["debug"]["llm_model"] is None
    assert result["debug"]["provider_type"] is None
    assert result["debug"]["usage"]["embedding_prompt_tokens"] == 10


async def test_grounded_answer_wraps_llm_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    for error in (TransientLLMServiceError("t"), PermanentLLMServiceError("p")):
        service = _grounded_service(monkeypatch, similarity=1.0, llm=_Llm(error=error))
        with pytest.raises(RuntimeError, match="LLM answer generation failed"):
            await service._run_grounded_answer(
                question="q", principal=_principal(), document_ids=[], top_k=2, rerank=False
            )


@pytest.mark.parametrize(
    ("answer", "not_found"),
    [("model said so", True), ("   ", False), (tools._NOT_FOUND_RESPONSE, False)],
)
async def test_grounded_answer_llm_not_found_variants(
    monkeypatch: pytest.MonkeyPatch, answer: str, not_found: bool
) -> None:
    llm = _Llm(result=_llm_result(answer, not_found=not_found))
    service = _grounded_service(monkeypatch, similarity=1.0, llm=llm)
    result = await service._run_grounded_answer(
        question="q", principal=_principal(), document_ids=[], top_k=2, rerank=False
    )
    assert result["not_found"] is True
    assert result["debug"]["llm_model"] == "m"
    assert result["debug"]["provider_key"] == "p"
    assert result["debug"]["usage"]["llm_prompt_tokens"] == 3
    assert result["debug"]["usage"]["total_tokens"] == 15


async def test_grounded_answer_filters_chunks_for_members(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = _Llm(result=_llm_result("answer"))
    service = _grounded_service(monkeypatch, similarity=1.0, llm=llm)

    async def _deny_all(session: Any, **kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(tools, "filter_chunks_by_document_access", _deny_all)
    result = await service._run_grounded_answer(
        question="q",
        principal=_principal(roles=["member"]),
        document_ids=[],
        top_k=2,
        rerank=False,
    )
    assert result["not_found"] is True
    assert result["debug"]["retrieval_count"] == 0


async def test_grounded_answer_success_returns_citations(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = _Llm(result=_llm_result("The handbook says yes."))
    service = _grounded_service(monkeypatch, similarity=1.0, llm=llm)
    result = await service._run_grounded_answer(
        question="q", principal=_principal(), document_ids=[], top_k=2, rerank=False
    )
    assert result["not_found"] is False
    assert result["response"] == "The handbook says yes."
    assert result["confidence"]["category"] in {"high", "medium", "low"}
    assert result["debug"]["llm_model"] == "m"


# ---- document_access ------------------------------------------------------------------------


def test_user_uuid_and_as_uuid() -> None:
    assert access._user_uuid(_principal(user_id=str(DOC_A))) == DOC_A
    assert access._user_uuid(_principal(user_id="not-a-uuid")) is None
    assert access._as_uuid(DOC_A) == DOC_A
    assert access._as_uuid(str(DOC_B)) == DOC_B
    assert access._as_uuid("garbage") is None


async def test_filter_authorized_documents_empty_and_admin_bypass() -> None:
    docs = [SimpleNamespace(id=DOC_A, restricted_from_ai=False)]
    admin = _principal(roles=["owner"])
    assert (
        await access.filter_authorized_documents(
            object(),
            principal=admin,
            organization_id=ORG,
            documents=[],
            action=Action.view,  # type: ignore[arg-type]
        )
        == []
    )
    kept = await access.filter_authorized_documents(
        object(),
        principal=admin,
        organization_id=ORG,
        documents=docs,
        action=Action.view,  # type: ignore[arg-type]
    )
    assert kept == docs


async def test_filter_authorized_documents_member_drops_denied_and_handles_bad_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs = [
        SimpleNamespace(id=DOC_A, restricted_from_ai=False),
        SimpleNamespace(id=DOC_B, restricted_from_ai=False),
    ]
    collection_calls: list[Any] = []

    async def _collections(session: Any, **kwargs: Any) -> list[str]:
        collection_calls.append(kwargs["user_id"])
        return ["c1"]

    async def _contexts(session: Any, **kwargs: Any) -> list[Any]:
        assert kwargs["subject_accessible_collection_ids"] in (["c1"], [])
        return [SimpleNamespace(resource_id=str(d.id)) for d in kwargs["documents"]]

    class _Auth:
        async def filter_accessible_resources(
            self, principal: Any, action: Any, ctxs: Any, s: Any
        ) -> Any:
            return [ctx for ctx in ctxs if ctx.resource_id == str(DOC_A)] + [
                SimpleNamespace(resource_id=None)
            ]

    monkeypatch.setattr(access, "get_subject_accessible_collection_ids", _collections)
    monkeypatch.setattr(access, "build_document_resource_contexts_batch", _contexts)
    monkeypatch.setattr(access, "_authorization_service", _Auth())

    member = _principal(roles=["member"], user_id=str(DOC_B))
    kept = await access.filter_authorized_documents(
        object(),
        principal=member,
        organization_id=ORG,
        documents=docs,
        action=Action.view,  # type: ignore[arg-type]
    )
    assert [d.id for d in kept] == [DOC_A]
    assert collection_calls == [DOC_B]

    anonymous = _principal(roles=["member"], user_id="not-a-uuid")
    kept = await access.filter_authorized_documents(
        object(),
        principal=anonymous,
        organization_id=ORG,
        documents=docs,
        action=Action.view,  # type: ignore[arg-type]
    )
    assert [d.id for d in kept] == [DOC_A]
    assert collection_calls == [DOC_B]  # no lookup without a valid user id

    assert await access.is_document_authorized(
        object(),
        principal=member,
        organization_id=ORG,
        document=docs[0],
        action=Action.view,  # type: ignore[arg-type]
    )
    assert not await access.is_document_authorized(
        object(),
        principal=member,
        organization_id=ORG,
        document=docs[1],
        action=Action.view,  # type: ignore[arg-type]
    )


async def test_filter_chunks_by_document_access(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks = [
        SimpleNamespace(document_id=DOC_A),
        SimpleNamespace(document_id=str(DOC_A)),
        SimpleNamespace(document_id="garbage"),
        SimpleNamespace(document_id=DOC_B),
    ]
    fetched: list[list[UUID]] = []

    class _Repo:
        async def get_documents_by_ids(self, session: Any, **kwargs: Any) -> list[Any]:
            fetched.append(kwargs["document_ids"])
            return [SimpleNamespace(id=DOC_A), SimpleNamespace(id=DOC_B)]

    async def _filter(session: Any, **kwargs: Any) -> list[Any]:
        return [d for d in kwargs["documents"] if d.id == DOC_A]

    monkeypatch.setattr(access, "_document_repository", _Repo())
    monkeypatch.setattr(access, "filter_authorized_documents", _filter)

    member = _principal(roles=["member"])
    kept = await access.filter_chunks_by_document_access(
        object(),
        principal=member,
        organization_id=ORG,
        chunks=chunks,  # type: ignore[arg-type]
    )
    assert kept == chunks[:2]
    assert fetched == [[DOC_A, DOC_B]]

    admin = _principal(roles=["admin"])
    assert (
        await access.filter_chunks_by_document_access(
            object(),
            principal=admin,
            organization_id=ORG,
            chunks=chunks,  # type: ignore[arg-type]
        )
        == [chunks[0], chunks[1], chunks[3]]  # a malformed id is dropped
    )
    assert (
        await access.filter_chunks_by_document_access(
            object(),
            principal=member,
            organization_id=ORG,
            chunks=[],  # type: ignore[arg-type]
        )
        == []
    )


async def test_grounded_answer_counts_rerank_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """R12-01: the reranker's LLM calls are part of the tool's reported usage."""

    class _Rerank:
        candidate_count = 4

        def __init__(self, score: float = 0.9) -> None:
            self.score = score

        async def rerank(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(key=c.key, rerank_score=self.score, rerank_rank=1)
                    for c in kwargs["candidates"]
                ],
                diagnostics=_RERANK_DIAGNOSTICS,
            )

    async def _profile(*_: Any, **__: Any) -> Any:
        raise RuntimeError("profile lookup failed")

    monkeypatch.setattr(tools, "resolve_task_profile_cached", _profile)
    service = _service(
        query_retrieval_service=_Retrieval(1.0),  # type: ignore[arg-type]
        llm_service=_Llm(result=_llm_result("The handbook says yes.")),  # type: ignore[arg-type]
        rerank_service=_Rerank(),  # type: ignore[arg-type]
    )
    result = await service._run_grounded_answer(
        question="q", principal=_principal(), document_ids=[], top_k=2, rerank=True
    )
    usage = result["debug"]["usage"]
    assert usage["rerank_prompt_tokens"] == 100
    assert usage["rerank_completion_tokens"] == 20
    assert usage["rerank_cost_usd"] == 0.25
    assert usage["total_tokens"] == 10 + 5 + 120

    # Weak support: the not-found path reports the rerank tokens too.
    weak = _service(
        query_retrieval_service=_Retrieval(0.0),  # type: ignore[arg-type]
        rerank_service=_Rerank(0.0),  # type: ignore[arg-type]
    )
    result = await weak._run_grounded_answer(
        question="q", principal=_principal(), document_ids=[], top_k=2, rerank=True
    )
    assert result["not_found"] is True
    assert result["debug"]["usage"]["rerank_prompt_tokens"] == 100
    assert result["debug"]["usage"]["total_tokens"] == 10 + 120
