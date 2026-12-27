"""Page numbers for prompts: only files with real pages have one.

The stored page number of a DOCX or TXT chunk counts paragraphs or text segments. A prompt that
shows it as a page makes the model name a page that does not exist.
"""

from __future__ import annotations


def real_page(filename: str, page_number: int | None) -> int | None:
    return page_number if filename.strip().lower().endswith(".pdf") else None


def page_line(filename: str, page_number: int | None) -> str:
    """The ``page_number=`` line of a source block, empty without a real page."""
    page = real_page(filename, page_number)
    return "" if page is None else f"page_number={page}\n"
