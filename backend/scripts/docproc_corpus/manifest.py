"""Corpus manifest and golden files on disk (R15-01)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from scripts.docproc_corpus.builder import CorpusEntry, write_corpus
from scripts.docproc_corpus.golden import compute_golden, runtime_params, sha256_hex

CORPUS_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "docproc_corpus"
MANIFEST_VERSION = 1


def _dump(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


def load_manifest(corpus_dir: Path = CORPUS_DIR) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((corpus_dir / "manifest.json").read_text())
    return manifest


def load_golden(name: str, corpus_dir: Path = CORPUS_DIR) -> dict[str, Any]:
    golden: dict[str, Any] = json.loads((corpus_dir / "golden" / f"{name}.json").read_text())
    return golden


def manifest_for(entries: Iterable[CorpusEntry], corpus_dir: Path) -> dict[str, Any]:
    files = []
    for entry in sorted(entries, key=lambda item: item.name):
        data = (corpus_dir / "files" / entry.name).read_bytes()
        record = asdict(entry)
        record.pop("extra")
        record["tags"] = list(entry.tags)
        record.update(size_bytes=len(data), sha256=sha256_hex(data))
        files.append(record)
    return {"version": MANIFEST_VERSION, "params": runtime_params(), "files": files}


def build_all(corpus_dir: Path = CORPUS_DIR) -> list[CorpusEntry]:
    """Regenerate files, manifest, and golden outputs (a deliberate, reviewed action)."""
    entries = write_corpus(corpus_dir / "files")
    _dump(corpus_dir / "manifest.json", manifest_for(entries, corpus_dir))
    refresh_golden(entries, corpus_dir)
    return entries


def refresh_golden(entries: Iterable[CorpusEntry], corpus_dir: Path = CORPUS_DIR) -> None:
    for entry in entries:
        golden = compute_golden(
            corpus_dir / "files" / entry.name,
            file_type=entry.file_type,
            tags=entry.tags,
            ocr_languages=entry.ocr_languages,
        )
        _dump(corpus_dir / "golden" / f"{entry.name}.json", golden)


def verify_manifest(corpus_dir: Path = CORPUS_DIR) -> list[str]:
    """Problems between the manifest and the files on disk (empty when consistent)."""
    problems: list[str] = []
    manifest = load_manifest(corpus_dir)
    listed = {record["name"] for record in manifest["files"]}
    for record in manifest["files"]:
        path = corpus_dir / "files" / record["name"]
        if not path.is_file():
            problems.append(f"{record['name']}: missing file")
        elif sha256_hex(path.read_bytes()) != record["sha256"]:
            problems.append(f"{record['name']}: sha256 differs from the manifest")
        if not (corpus_dir / "golden" / f"{record['name']}.json").is_file():
            problems.append(f"{record['name']}: missing golden output")
    on_disk = {p.name for p in (corpus_dir / "files").iterdir()} if listed else set()
    problems.extend(f"{name}: not in the manifest" for name in sorted(on_disk - listed))
    return problems
