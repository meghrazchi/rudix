"""Hostile DOCX inputs for the Python extractor (1.5.0, R15-07 security review).

DOCX extraction stays in Python (R15-06), so the docproc fuzz targets have no DOCX entry
point; this test is its stand-in: deterministic mutations of the corpus DOCX files (raw byte
flips, damaged or truncated XML parts, missing parts, re-zipped archives) must either extract
or fail with ``ValueError`` (``malformed docx file`` or the archive-limit message). XML
external entities are never resolved, and entity expansion ("billion laughs") is refused.
"""

from __future__ import annotations

import io
import random
import zipfile
from pathlib import Path

import pytest

from app.domains.documents.services.archive_limits import ArchiveLimitError
from app.domains.documents.services.text_extraction import extract_text_sections

_FILES = Path(__file__).parent / "fixtures" / "docproc_corpus" / "files"
_SEEDS = ("docx_plain.docx", "docx_tables_links.docx")
_SPLICES = (b"<w:p>", b"</w:body>", b"<w:tbl><w:tr>", b"&amp;", b"\x00", b"<!--", b"]]>")
_ROUNDS = 400


def _parts(data: bytes) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return [(info.filename, archive.read(info)) for info in archive.infolist()]


def _zip(parts: list[tuple[str, bytes]]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts:
            archive.writestr(name, body)
    return out.getvalue()


def _mutate(seed: bytes, rng: random.Random) -> bytes:
    kind = rng.randrange(3)
    if kind == 0:
        raw = bytearray(seed)
        for _ in range(rng.randint(1, 8)):
            raw[rng.randrange(len(raw))] ^= 1 << rng.randrange(8)
        return bytes(raw)
    parts = _parts(seed)
    index = rng.randrange(len(parts))
    name, body = parts[index]
    damaged = bytearray(body)
    operation = rng.randrange(3)
    if operation == 0:
        del damaged[rng.randrange(len(damaged) + 1) :]
    elif operation == 1:
        for _ in range(rng.randint(1, 8)):
            if damaged:
                damaged[rng.randrange(len(damaged))] = rng.randrange(256)
    else:
        at = rng.randrange(len(damaged) + 1)
        damaged[at:at] = rng.choice(_SPLICES)
    parts[index] = (name, bytes(damaged))
    if kind == 2 and len(parts) > 1:
        del parts[rng.randrange(len(parts))]
    return _zip(parts)


def test_mutated_docx_files_extract_or_fail_with_value_error_only() -> None:
    rng = random.Random(1507)
    seeds = [(_FILES / name).read_bytes() for name in _SEEDS]
    outcomes = {"extracted": 0, "refused": 0}
    for _ in range(_ROUNDS):
        data = _mutate(rng.choice(seeds), rng)
        try:
            extract_text_sections(file_type="docx", content=data)
        except ValueError as exc:
            # Fixed, safe messages only: never a path, a part name, or document text.
            assert str(exc) in {
                "malformed docx file",
                "docx archive exceeds the expansion limits",
                "extracted document contains no text",
            }, str(exc)
            outcomes["refused"] += 1
        else:
            outcomes["extracted"] += 1
    # Both outcomes occur, so the mutations reach the parser and not only the ZIP reader.
    assert outcomes["extracted"] > 0
    assert outcomes["refused"] > 0


def _with_document_xml(prolog: str, run_text: str) -> bytes:
    parts = _parts((_FILES / "docx_plain.docx").read_bytes())
    xml = dict(parts)["word/document.xml"].decode("utf-8")
    declaration, rest = xml.split("?>", 1)
    rest = rest.replace("<w:body>", f"<w:body><w:p><w:r><w:t>{run_text}</w:t></w:r></w:p>", 1)
    document = (declaration + "?>" + prolog + rest).encode("utf-8")
    return _zip([(n, document if n == "word/document.xml" else b) for n, b in parts])


def test_external_entities_are_never_resolved(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("XXE-MARKER-NOT-FOR-DOCUMENTS")
    data = _with_document_xml(
        f'<!DOCTYPE w:document [<!ENTITY xxe SYSTEM "{secret.as_uri()}">]>', "&xxe;"
    )
    sections = extract_text_sections(file_type="docx", content=data)
    assert "XXE-MARKER" not in " ".join(section.text for section in sections)


def test_entity_expansion_is_refused() -> None:
    entities = '<!ENTITY a "aaaaaaaaaa">' + "".join(
        f'<!ENTITY {chr(98 + level)} "{("&" + chr(97 + level) + ";") * 10}">' for level in range(9)
    )
    data = _with_document_xml(f"<!DOCTYPE w:document [{entities}]>", "&j;")
    with pytest.raises(ValueError, match="malformed docx file"):
        extract_text_sections(file_type="docx", content=data)


def test_a_declared_expansion_bomb_is_refused_before_parsing() -> None:
    bomb = (_FILES / "hostile_zip_bomb.docx").read_bytes()
    with pytest.raises(ArchiveLimitError):
        extract_text_sections(file_type="docx", content=bomb)
