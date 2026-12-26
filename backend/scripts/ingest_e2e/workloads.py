"""Documents of the benchmark: files of the parity corpus and larger ones built from them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from scripts.docproc_corpus.manifest import CORPUS_DIR

FILES = CORPUS_DIR / "files"


@dataclass(frozen=True)
class Item:
    name: str
    data: bytes

    @property
    def file_type(self) -> str:
        return self.name.rsplit(".", 1)[1]


def corpus(name: str) -> Item:
    return Item(name, (FILES / name).read_bytes())


def _concatenated(name: str, sources: list[str], copies: int) -> Item:
    import fitz  # type: ignore[import-untyped]

    target = fitz.open()
    for _ in range(copies):
        for source in sources:
            with fitz.open(FILES / source) as part:
                target.insert_pdf(part)
    return Item(name, target.tobytes(garbage=3, deflate=True))


def _small(count: int) -> list[Item]:
    names = ["txt_long.txt", "docx_plain.docx", "text_en_3p.pdf", "layout_tables_2p.pdf"]
    return [corpus(names[i % len(names)]) for i in range(count)]


WORKLOADS: dict[str, Callable[[], list[Item]]] = {
    # One document at a time.
    "txt_small": lambda: [corpus("txt_long.txt")],
    "docx_small": lambda: [corpus("docx_plain.docx")],
    "pdf_text_200p": lambda: [corpus("large_text_200p.pdf")],
    "pdf_tables_300p": lambda: [_concatenated("tables.pdf", ["layout_tables_2p.pdf"], 150)],
    "pdf_scan_48p": lambda: [_concatenated("scan.pdf", ["large_scan_12p.pdf"], 4)],
    # Many at once: only small ones, and small ones queued behind large scans.
    "burst_small_40": lambda: _small(40),
    "burst_mixed_40": lambda: [
        *[_concatenated(f"scan{i}.pdf", ["large_scan_12p.pdf"], 2) for i in range(2)],
        *_small(38),
    ],
}


def load(name: str) -> list[Item]:
    return WORKLOADS[name]()
