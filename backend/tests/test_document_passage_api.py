"""``GET /documents/{id}/chunks/{id}/passage`` and the page of a citation."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import JSON, literal
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat import citation_places
from app.application.chat.citation_places import load_sections, pages_around, with_places
from app.application.documents import passage as passage_module
from app.auth.token_codec import create_app_access_token
from app.clients import object_storage_client
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.document import DocumentPage
from app.models.enums import DocumentStatus
from tests.test_citation_preview_api_f319 import _auth_headers, _seed_org_user, citation_client
from tests.test_page_render import write_pdf

__all__ = ["citation_client"]
pytestmark = pytest.mark.asyncio

PAGES = [
    "Travel rules.\nTrains are booked by the office and paid in",
    "advance. Hotels cost at most 120 euros.\nMeals are paid back.",
]
CHUNK = " ".join(page.replace("\n", " ") for page in PAGES)


class FakeS3:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def get_object(self, **_kw: Any) -> dict[str, Any]:
        import io

        return {"Body": io.BytesIO(self.body), "ContentLength": len(self.body)}


async def seed(
    session: AsyncSession, org: Any, user: Any, *, file_type: str = "pdf", **chunk: Any
) -> tuple[Any, Any]:
    repository = DocumentRepository()
    document = await repository.create_document(
        session,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=f"rules.{file_type}",
        file_type=file_type,
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4().hex}",
        status=DocumentStatus.indexed.value,
        source="manual upload",
        language="en",
        checksum=uuid4().hex * 2,
    )
    document.page_count = 2
    for number, text in enumerate(PAGES, start=1):
        session.add(
            DocumentPage(
                document_id=document.id, page_number=number, text=text, char_count=len(text)
            )
        )
    stored = await repository.create_document_chunk(
        session,
        document_id=document.id,
        chunk_index=0,
        token_count=20,
        embedding_model="m",
        index_version="v1",
        qdrant_point_id=uuid4().hex,
        **{"page_number": 1, "text": CHUNK, "section_path": "page:1", **chunk},
    )
    await session.commit()
    return document, stored


async def fetch(client: AsyncClient, org: Any, user: Any, path: str, **params: int) -> Any:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    headers = _auth_headers(token=token, organization_id=str(org.id), request_id="r")
    return await client.get(f"/api/v1/documents/{path}/passage", headers=headers, params=params)


def quote(text: str) -> dict[str, int]:
    return {"start": CHUNK.index(text), "end": CHUNK.index(text) + len(text)}


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeS3:
    fake = FakeS3(write_pdf(tmp_path / "rules.pdf", PAGES).read_bytes())
    monkeypatch.setattr(object_storage_client, "get_object_storage_client", lambda: fake)
    return fake


async def test_quote_is_marked_on_its_own_page(
    citation_client: AsyncClient, db_session: AsyncSession, storage: FakeS3
) -> None:
    org, user = await _seed_org_user(db_session)
    document, chunk = await seed(db_session, org, user)
    path = f"{document.id}/chunks/{chunk.id}"

    response = await fetch(citation_client, org, user, path, **quote("Hotels cost at most"))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    # The chunk is stored with page 1; the quote is on page 2.
    assert (body["page_number"], body["page_count"], body["section"]) == (2, 2, None)
    assert body["page_mark"] == "exact"
    assert body["text"][body["highlight_start"] : body["highlight_end"]] == "Hotels cost at most"
    [page] = body["pages"]
    assert page["image"].startswith("data:image/jpeg;base64,") and len(page["boxes"]) == 1

    both = (
        await fetch(citation_client, org, user, path, **quote("office and paid in advance."))
    ).json()
    assert [p["page_number"] for p in both["pages"]] == [1, 2]
    assert all(len(p["boxes"]) == 1 for p in both["pages"])

    # Offsets outside the chunk, or none: the page is shown and nothing is marked.
    for params in ({}, {"start": 5, "end": 99_999}):
        unmarked = (await fetch(citation_client, org, user, path, **params)).json()
        assert (unmarked["page_mark"], unmarked["highlight_start"]) == ("none", None)
        assert unmarked["pages"][0]["boxes"] == []


async def test_scan_marks_the_area_only_when_it_is_known(
    citation_client: AsyncClient,
    db_session: AsyncSession,
    storage: FakeS3,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage.body = write_pdf(tmp_path / "scan.pdf", ["", ""]).read_bytes()
    org, user = await _seed_org_user(db_session)
    document, chunk = await seed(db_session, org, user)
    path = f"{document.id}/chunks/{chunk.id}"
    span = quote("Hotels cost at most")
    assert (await fetch(citation_client, org, user, path, **span)).json()["page_mark"] == "none"

    box = [0.1, 0.2, 0.9, 0.3]
    regions = [
        {"page": 1, "start": 0, "end": len(PAGES[0]), "boxes": []},
        {"page": 2, "start": 0, "end": len(PAGES[1]), "boxes": [box]},
    ]
    chunk.source_regions = regions
    await db_session.commit()
    body = (await fetch(citation_client, org, user, path, **span)).json()
    assert body["page_mark"] == "area"
    assert [(p["page_number"], p["boxes"]) for p in body["pages"]] == [(2, [box])]

    # The place in the text is not certain: an area counts only for a chunk on one page.
    monkeypatch.setattr(passage_module, "locate_quote", lambda *_a, **_k: [])
    assert (await fetch(citation_client, org, user, path, **span)).json()["page_mark"] == "none"
    chunk.source_regions = [{**regions[1], "page": 1}]
    await db_session.commit()
    assert (await fetch(citation_client, org, user, path, **span)).json()["page_mark"] == "area"


@pytest.mark.parametrize("failure", ["no storage", "broken file", "storage error"])
async def test_page_that_cannot_be_drawn_still_shows_the_text(
    citation_client: AsyncClient,
    db_session: AsyncSession,
    storage: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    storage.body = b"broken"
    if failure == "no storage":
        monkeypatch.setattr(object_storage_client, "get_object_storage_client", lambda: None)
    elif failure == "storage error":
        monkeypatch.setattr(storage, "get_object", lambda **_k: 1 / 0)
    org, user = await _seed_org_user(db_session)
    document, chunk = await seed(db_session, org, user)
    response = await fetch(
        citation_client, org, user, f"{document.id}/chunks/{chunk.id}", **quote("Hotels cost")
    )
    body = response.json()
    assert (body["page_number"], body["page_mark"], body["text"]) == (2, "none", CHUNK)
    assert body["pages"] == [
        {"page_number": 2, "image": None, "width": None, "height": None, "boxes": []}
    ]


async def test_text_file_has_a_section_and_no_page(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _seed_org_user(db_session)
    document, chunk = await seed(
        db_session, org, user, file_type="docx", section_path="Travel > Hotels", page_number=37
    )
    body = (
        await fetch(
            citation_client, org, user, f"{document.id}/chunks/{chunk.id}", **quote("Hotels")
        )
    ).json()
    assert (body["page_number"], body["page_count"], body["pages"]) == (None, None, [])
    assert body["section"] == "Travel > Hotels"
    assert body["highlight_start"] == CHUNK.index("Hotels")


async def test_passages_stay_inside_the_organization(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _seed_org_user(db_session)
    document, chunk = await seed(db_session, org, user, file_type="txt")
    other, _ = await seed(db_session, org, user, file_type="txt")
    stranger_org, stranger = await _seed_org_user(db_session)
    path = f"{document.id}/chunks/{chunk.id}"
    assert (await fetch(citation_client, stranger_org, stranger, path)).status_code == 404
    # A chunk of another document is not served through this one.
    wrong = await fetch(citation_client, org, user, f"{other.id}/chunks/{chunk.id}")
    assert wrong.status_code == 404

    cited = [citation(document, chunk, "Hotels")]
    assert await with_places(db_session, organization_id=stranger_org.id, citations=cited) == cited


def citation(document: Any, chunk: Any, text: str | None) -> ChatCitationResponse:
    span = quote(text) if text else {"start": None, "end": None}
    return ChatCitationResponse(
        document_id=str(document.id),
        chunk_id=str(chunk.id),
        filename=document.filename,
        page_number=chunk.page_number,
        score=1.0,
        similarity_score=1.0,
        text_snippet=text,
        start_offset=span["start"],
        end_offset=span["end"],
    )


async def test_citations_get_the_page_of_their_quote(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed_org_user(db_session)
    pdf, pdf_chunk = await seed(db_session, org, user)
    docx, docx_chunk = await seed(
        db_session, org, user, file_type="docx", section_path="Hotels", page_number=37
    )
    cited = [
        citation(pdf, pdf_chunk, "Hotels cost"),
        citation(pdf, pdf_chunk, None),
        citation(docx, docx_chunk, "Hotels cost"),
    ]

    async def places() -> list[tuple[int | None, str | None]]:
        placed = await with_places(db_session, organization_id=org.id, citations=cited)
        return [(c.page_number, c.source_section) for c in placed]

    assert await places() == [(2, None), (1, None), (None, "Hotels")]
    assert await load_sections(db_session, [pdf_chunk.id, docx_chunk.id]) == {
        docx_chunk.id: "Hotels"
    }
    assert await load_sections(db_session, []) == {}
    assert await with_places(db_session, organization_id=org.id, citations=[]) == []

    # With stored regions the pages are known, also when they are gone from the database.
    column = literal([{"page": 2, "start": 0, "end": 40}], JSON).label("source_regions")
    monkeypatch.setattr(citation_places, "region_columns", lambda: [column])
    assert (await places())[0] == (2, None)


async def test_region_columns_follow_the_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    class Chunk:
        pass

    monkeypatch.setattr(citation_places, "DocumentChunk", Chunk)
    assert citation_places.region_columns() == []
    Chunk.source_regions = DocumentPage.text  # type: ignore[attr-defined]
    assert [column.key for column in citation_places.region_columns()] == ["source_regions"]


def test_pages_around_stop_when_the_chunk_is_covered() -> None:
    sizes = {1: 500, 2: 100, 3: 100, 4: 400, 6: 100}
    assert pages_around(sizes, 3, 150) == [1, 2, 3, 4]
    assert pages_around(sizes, 9, 150) == []
