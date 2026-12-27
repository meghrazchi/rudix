"""The cited passage of a document, ready to be shown."""

from typing import Literal

from pydantic import BaseModel, Field


class PassagePageResponse(BaseModel):
    page_number: int = Field(ge=1)
    # ``data:`` URL of the page; null when the page could not be drawn.
    image: str | None = None
    width: int | None = None
    height: int | None = None
    # ``[x0, y0, x1, y1]`` as fractions of the page, origin top left.
    boxes: list[tuple[float, float, float, float]] = Field(default_factory=list)


class DocumentPassageResponse(BaseModel):
    document_id: str
    chunk_id: str
    filename: str
    file_type: str
    # Only for files with pages.
    page_number: int | None = None
    page_count: int | None = None
    section: str | None = None
    text: str
    highlight_start: int | None = None
    highlight_end: int | None = None
    pages: list[PassagePageResponse] = Field(default_factory=list)
    # ``exact``: the quote itself is marked on the page. ``area``: only the part of the page it
    # is in is known. ``none``: nothing is marked.
    page_mark: Literal["exact", "area", "none"] = "none"
