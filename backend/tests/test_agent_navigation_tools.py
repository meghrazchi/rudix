"""Compact navigation tools (R13-02): ``list_documents``, ``get_document_outline``, and
``read_chunks`` through the executor, with validation, authorization, cross-organization
isolation, the per-call token cap, and safe errors."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import ToolCall, ToolErrorCode, ToolResult
from app.domains.agents.services import AgentToolExecutor, ToolRegistry, build_default_tool_specs
from app.domains.agents.services import document_navigation_tools as nav_module
from app.domains.agents.services.document_navigation_tools import (
    DocumentNavigationToolService,
    cap_passage,
    outline_sections,
    register_document_navigation_handlers,
)
from app.domains.agents.services.tool_input_schemas import validate_value
from app.domains.agents.services.tool_model_texts import RESULT_SUMMARY_SCHEMAS
from app.domains.documents.repositories.chunk_reads import ChunkOutlineRow, ChunkReadRepository
from app.domains.documents.repositories.documents import DocumentRepository
from app.models import Organization, User
from app.models.enums import AgentRunStatus, DocumentStatus

pytestmark = pytest.mark.isolation

SECRET_TEXT = "The retention period for payroll records is seven years."


class _SessionScope(AbstractAsyncContextManager[AsyncSession]):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


def _factory(session: AsyncSession) -> Callable[[], _SessionScope]:
    return lambda: _SessionScope(session)


def _principal(user: UUID, org: UUID | str | None, role: str = "viewer") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user),
        organization_id=str(org) if org is not None else None,
        email=None,
        roles=[role],
        auth_provider="app",
    )


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> dict[str, Any]:
    org_a = Organization(name="Nav Org A", slug="nav-org-a")
    org_b = Organization(name="Nav Org B", slug="nav-org-b")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    user_a = User(organization_id=org_a.id, external_auth_id="nav-a", email="nav-a@example.com")
    user_b = User(organization_id=org_b.id, external_auth_id="nav-b", email="nav-b@example.com")
    db_session.add_all([user_a, user_b])
    await db_session.flush()
    repo = DocumentRepository()

    async def _document(org: Organization, user: User, name: str, status: str) -> Any:
        return await repo.create_document(
            db_session,
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=name,
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"{org.id}/{name}",
            status=status,
        )

    async def _chunk(document: Any, index: int, **kwargs: Any) -> Any:
        return await repo.create_document_chunk(
            db_session,
            document_id=document.id,
            chunk_index=index,
            text=kwargs.pop("text", f"Chunk {index} text."),
            token_count=8,
            embedding_model="text-embedding-3-small",
            index_version=kwargs.pop("index_version", settings.document_index_version),
            **kwargs,
        )

    handbook = await _document(org_a, user_a, "Handbook.pdf", DocumentStatus.indexed.value)
    sections = ["Intro", "Intro", "Pay", "Pay", "Leave"]
    handbook_chunks = [
        await _chunk(
            handbook,
            index,
            page_number=index + 1,
            section_path=section,
            text=SECRET_TEXT if index == 2 else f"Chunk {index} text.",
        )
        for index, section in enumerate(sections)
    ]
    stale = await _chunk(handbook, 9, index_version="retired-v0")
    notes = await _document(org_a, user_a, "Notes.txt", DocumentStatus.indexed.value)
    note_chunks = [await _chunk(notes, i, page_number=1 + i // 2) for i in range(3)]
    draft = await _document(org_a, user_a, "Draft.pdf", DocumentStatus.processing.value)
    draft_chunk = await _chunk(draft, 0)
    gone = await _document(org_a, user_a, "Gone.pdf", DocumentStatus.deleted.value)
    await _chunk(gone, 0)
    other = await _document(org_b, user_b, "Other.pdf", DocumentStatus.indexed.value)
    other_chunk = await _chunk(other, 0, text="Org B private text.")
    await db_session.flush()
    return {
        "org_a": org_a.id,
        "org_b": org_b.id,
        "user_a": user_a.id,
        "handbook": handbook.id,
        "handbook_chunks": [chunk.id for chunk in handbook_chunks],
        "stale_chunk": stale.id,
        "notes": notes.id,
        "note_chunks": [chunk.id for chunk in note_chunks],
        "draft": draft.id,
        "draft_chunk": draft_chunk.id,
        "gone": gone.id,
        "other": other.id,
        "other_chunk": other_chunk.id,
    }


async def _execute(
    db_session: AsyncSession,
    seeded: dict[str, Any],
    tool_name: str,
    arguments: dict[str, Any],
    *,
    principal: AuthenticatedPrincipal | None = None,
    service: DocumentNavigationToolService | None = None,
) -> ToolResult:
    registry = ToolRegistry(specs=build_default_tool_specs())
    register_document_navigation_handlers(
        registry=registry,
        service=service or DocumentNavigationToolService(session_factory=_factory(db_session)),
    )
    executor = AgentToolExecutor(registry=registry, repository=AgentRunRepository())
    run = await AgentRunRepository().create_agent_run(
        db_session,
        organization_id=seeded["org_a"],
        user_id=seeded["user_a"],
        status=AgentRunStatus.running.value,
    )
    return await executor.execute(
        session=db_session,
        call=ToolCall(
            run_id=str(run.id),
            tool_name=tool_name,
            organization_id=str(seeded["org_a"]),
            user_id=str(seeded["user_a"]),
            arguments=arguments,
        ),
        principal=principal or _principal(seeded["user_a"], seeded["org_a"]),
    )


def _assert_summary_shape(tool_name: str, output: dict[str, Any]) -> None:
    assert validate_value(output, RESULT_SUMMARY_SCHEMAS[tool_name]) is None


# --- list_documents ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_documents_pages_compact_rows_of_the_organization(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    admin = _principal(seeded["user_a"], seeded["org_a"], role="admin")
    first = await _execute(db_session, seeded, "list_documents", {"limit": 2}, principal=admin)
    assert first.success and first.output is not None
    _assert_summary_shape("list_documents", first.output)
    assert first.output["total"] == 3
    assert first.output["has_more"] is True and first.output["next_offset"] == 2
    assert set(first.output["items"][0]) == {
        "document_id",
        "filename",
        "file_type",
        "status",
        "page_count",
        "updated_at",
    }
    # Members get no total: an org-wide count would reveal documents they may not list.
    viewer_page = await _execute(db_session, seeded, "list_documents", {"limit": 2})
    assert viewer_page.output is not None
    _assert_summary_shape("list_documents", viewer_page.output)
    assert "total" not in viewer_page.output and viewer_page.output["has_more"] is True
    second = await _execute(db_session, seeded, "list_documents", {"limit": 2, "offset": 2})
    assert second.output is not None
    assert second.output["has_more"] is False and second.output["next_offset"] is None
    names = {row["filename"] for row in first.output["items"] + second.output["items"]}
    # Deleted (and deleting) documents are never listed.
    assert names == {"Handbook.pdf", "Notes.txt", "Draft.pdf"}
    assert "Other.pdf" not in str(first.output) + str(second.output)

    indexed = await _execute(
        db_session, seeded, "list_documents", {"status": "indexed"}, principal=admin
    )
    assert indexed.output is not None and indexed.output["total"] == 2


@pytest.mark.asyncio
async def test_list_documents_applies_the_document_policy_for_members(
    db_session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _only_notes(session: Any, **kwargs: Any) -> list[Any]:
        del session
        return [doc for doc in kwargs["documents"] if doc.filename == "Notes.txt"]

    monkeypatch.setattr(nav_module, "filter_authorized_documents", _only_notes)
    member = _principal(seeded["user_a"], seeded["org_a"], role="member")
    result = await _execute(db_session, seeded, "list_documents", {}, principal=member)
    assert result.output is not None
    assert [row["filename"] for row in result.output["items"]] == ["Notes.txt"]
    assert "total" not in result.output


@pytest.mark.parametrize(
    "arguments",
    [
        {"status": "archived"},
        {"status": "deleted"},
        {"status": "delete_requested"},
        {"limit": 0},
        {"limit": "5"},
        {"offset": True},
    ],
)
@pytest.mark.asyncio
async def test_list_documents_rejects_invalid_arguments(
    db_session: AsyncSession, seeded: dict[str, Any], arguments: dict[str, Any]
) -> None:
    result = await _execute(db_session, seeded, "list_documents", arguments)
    assert not result.success and result.error is not None
    assert result.error.code is ToolErrorCode.validation_failed


# --- get_document_outline ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_outline_groups_sections_with_pages_and_first_chunk(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    result = await _execute(
        db_session, seeded, "get_document_outline", {"document_id": str(seeded["handbook"])}
    )
    assert result.success and result.output is not None
    output = result.output
    _assert_summary_shape("get_document_outline", output)
    assert output["outline_by"] == "section"
    assert output["total"] == 3 and output["has_more"] is False
    assert [item["title"] for item in output["items"]] == ["Intro", "Pay", "Leave"]
    pay = output["items"][1]
    assert pay["first_chunk_id"] == str(seeded["handbook_chunks"][2])
    assert (pay["page_start"], pay["page_end"], pay["chunk_count"]) == (3, 4, 2)
    assert SECRET_TEXT not in str(output)

    paged = await _execute(
        db_session,
        seeded,
        "get_document_outline",
        {"document_id": str(seeded["handbook"]), "limit": 1, "offset": 1},
    )
    assert paged.output is not None
    assert [item["title"] for item in paged.output["items"]] == ["Pay"]
    assert paged.output["has_more"] is True


@pytest.mark.asyncio
async def test_outline_falls_back_to_pages(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    result = await _execute(
        db_session, seeded, "get_document_outline", {"document_id": str(seeded["notes"])}
    )
    assert result.output is not None
    assert result.output["outline_by"] == "page"
    assert [(i["page_start"], i["chunk_count"]) for i in result.output["items"]] == [(1, 2), (2, 1)]
    assert all(item["title"] is None for item in result.output["items"])


def test_outline_sections_handles_missing_pages_and_long_titles() -> None:
    long_title = "S" * 300
    rows = [
        ChunkOutlineRow(chunk_id=uuid4(), chunk_index=0, page_number=None, section_path=None),
        ChunkOutlineRow(chunk_id=uuid4(), chunk_index=1, page_number=5, section_path=long_title),
        ChunkOutlineRow(chunk_id=uuid4(), chunk_index=2, page_number=2, section_path=long_title),
    ]
    outline_by, sections = outline_sections(rows)
    assert outline_by == "section"
    assert sections[0]["page_start"] is None and sections[0]["title"] is None
    assert len(sections[1]["title"]) == 120
    assert (sections[1]["page_start"], sections[1]["page_end"]) == (2, 5)
    assert outline_sections([]) == ("page", [])


@pytest.mark.asyncio
async def test_outline_of_another_organizations_document_is_not_found(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    result = await _execute(
        db_session, seeded, "get_document_outline", {"document_id": str(seeded["other"])}
    )
    assert not result.success and result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed
    assert result.error.safe_message == "Tool call is not authorized."
    assert "Other.pdf" not in result.model_dump_json()


@pytest.mark.parametrize("document_key", ["draft", "gone"])
@pytest.mark.asyncio
async def test_outline_of_a_document_that_is_not_indexed_looks_missing(
    db_session: AsyncSession, seeded: dict[str, Any], document_key: str
) -> None:
    # Its chunk rows exist in the current index version, but ``read_chunks`` would not
    # return them, so the outline does not offer them either.
    result = await _execute(
        db_session, seeded, "get_document_outline", {"document_id": str(seeded[document_key])}
    )
    assert not result.success and result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed


@pytest.mark.asyncio
async def test_outline_of_a_denied_document_looks_missing(
    db_session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _deny(session: Any, **kwargs: Any) -> bool:
        del session, kwargs
        return False

    monkeypatch.setattr(nav_module, "is_document_authorized", _deny)
    result = await _execute(
        db_session, seeded, "get_document_outline", {"document_id": str(seeded["handbook"])}
    )
    assert result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed


@pytest.mark.parametrize(
    "arguments", [{}, {"document_id": "nope"}, {"document_id": 7}, {"document_id": "x", "limit": 0}]
)
@pytest.mark.asyncio
async def test_outline_rejects_invalid_arguments(
    db_session: AsyncSession, seeded: dict[str, Any], arguments: dict[str, Any]
) -> None:
    if arguments.get("document_id") == "x":
        arguments = {"document_id": str(seeded["handbook"]), "limit": 0}
    result = await _execute(db_session, seeded, "get_document_outline", arguments)
    assert result.error is not None
    assert result.error.code is ToolErrorCode.validation_failed


# --- read_chunks -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_chunks_returns_passages_and_hides_unavailable_chunks(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    wanted = [
        str(seeded["handbook_chunks"][2]),
        str(seeded["other_chunk"]),  # another organization
        str(seeded["draft_chunk"]),  # document not indexed
        str(seeded["stale_chunk"]),  # inactive index version
        str(uuid4()),  # missing
        str(seeded["note_chunks"][0]),
        str(seeded["handbook_chunks"][2]),  # duplicate
    ]
    result = await _execute(db_session, seeded, "read_chunks", {"chunk_ids": wanted})
    assert result.success and result.output is not None
    output = result.output
    _assert_summary_shape("read_chunks", output)
    assert [item["chunk_id"] for item in output["items"]] == [wanted[0], wanted[5]]
    assert output["items"][0]["passage"] == SECRET_TEXT
    assert output["items"][0]["filename"] == "Handbook.pdf"
    assert output["items"][0]["truncated"] is False
    assert output["unavailable_chunk_ids"] == wanted[1:5]
    assert output["deferred_chunk_ids"] == []
    assert "Org B private text" not in str(output)
    assert output["token_cap"] == settings.agent_read_chunks_max_tokens


@pytest.mark.asyncio
async def test_read_chunks_caps_the_text_per_call(
    db_session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "agent_read_chunks_max_tokens", 10)
    wanted = [str(seeded["handbook_chunks"][2]), str(seeded["note_chunks"][0])]
    result = await _execute(db_session, seeded, "read_chunks", {"chunk_ids": wanted})
    assert result.output is not None
    _assert_summary_shape("read_chunks", result.output)
    (first,) = result.output["items"]
    assert first["chunk_id"] == wanted[0]
    assert first["truncated"] is True and first["passage"].endswith("…")
    assert len(first["passage"]) <= 40
    # The cap is used up: the second chunk is deferred, not returned empty or unavailable.
    assert result.output["deferred_chunk_ids"] == [wanted[1]]
    assert result.output["unavailable_chunk_ids"] == []


def test_cap_passage_rules() -> None:
    assert cap_passage("  a   b  ", 5) == ("a b", False, 1)
    assert cap_passage("abcdefghij", 0) == ("", True, 0)
    assert cap_passage("abcdefghijkl", 2) == ("abcdefg…", True, 2)


@pytest.mark.asyncio
async def test_read_chunks_applies_the_cite_policy_for_members(
    db_session: AsyncSession, seeded: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    async def _deny_all(session: Any, **kwargs: Any) -> list[Any]:
        del session
        seen.append(kwargs["action"].value)
        return []

    monkeypatch.setattr(nav_module, "filter_authorized_documents", _deny_all)
    member = _principal(seeded["user_a"], seeded["org_a"], role="member")
    chunk = str(seeded["handbook_chunks"][0])
    result = await _execute(
        db_session, seeded, "read_chunks", {"chunk_ids": [chunk]}, principal=member
    )
    assert result.output is not None
    assert result.output["items"] == [] and result.output["unavailable_chunk_ids"] == [chunk]
    assert seen == ["cite"]


@pytest.mark.parametrize(
    "chunk_ids", [None, [], "abc", [1], ["not-a-uuid"], [str(uuid4()) for _ in range(11)]]
)
@pytest.mark.asyncio
async def test_read_chunks_rejects_invalid_arguments(
    db_session: AsyncSession, seeded: dict[str, Any], chunk_ids: Any
) -> None:
    result = await _execute(db_session, seeded, "read_chunks", {"chunk_ids": chunk_ids})
    assert result.error is not None
    assert result.error.code is ToolErrorCode.validation_failed


# --- authorization and organization context ----------------------------------------------


@pytest.mark.asyncio
async def test_a_principal_of_another_organization_is_refused(
    db_session: AsyncSession, seeded: dict[str, Any]
) -> None:
    intruder = _principal(seeded["user_a"], seeded["org_b"])
    result = await _execute(
        db_session,
        seeded,
        "read_chunks",
        {"chunk_ids": [str(seeded["handbook_chunks"][2])]},
        principal=intruder,
    )
    assert result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed
    assert SECRET_TEXT not in result.model_dump_json()


@pytest.mark.parametrize("org", [None, "not-a-uuid"])
@pytest.mark.asyncio
async def test_handlers_need_a_valid_organization_context(
    db_session: AsyncSession, org: str | None
) -> None:
    service = DocumentNavigationToolService(session_factory=_factory(db_session))
    call = ToolCall(
        run_id="run-1", tool_name="list_documents", organization_id="x" * 3, user_id="u-1"
    )
    with pytest.raises(Exception, match="organization context"):
        await service.list_documents(call, _principal(uuid4(), org))


def test_registration_skips_specs_the_registry_does_not_hold() -> None:
    registry = ToolRegistry()
    service = register_document_navigation_handlers(registry=registry)
    assert isinstance(service, DocumentNavigationToolService)
    assert registry.list_tool_names() == ()


@pytest.mark.asyncio
async def test_chunk_repository_returns_nothing_for_empty_input(db_session: AsyncSession) -> None:
    repo = ChunkReadRepository()
    org = uuid4()
    assert (
        await repo.get_chunks_with_documents(
            db_session, organization_id=org, chunk_ids=[], index_versions=["v1"]
        )
        == []
    )
    assert (
        await repo.get_chunks_with_documents(
            db_session, organization_id=org, chunk_ids=[uuid4()], index_versions=[]
        )
        == []
    )
