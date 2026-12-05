"""Load and validate the CI evaluation datasets in ``ci/eval/`` (stdlib only).

Used by ``ci/scripts/eval_bootstrap.py``. The format is described in ``ci/eval/README.md``:

  ci/eval/default/manifest.json   the managed set and gate (names, description, thresholds)
  ci/eval/default/dataset.json    the default documents and questions
  ci/eval/custom/*.json           extra datasets in the same format, merged with the default

Question and document keys must be unique across every loaded dataset. Every problem is a
``DatasetError`` with a message that names the file and key, never document text.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
DOCUMENT_SUFFIXES = (".txt", ".pdf", ".docx")
DIFFICULTIES = ("easy", "medium", "hard")
LANGUAGES = ("en", "de", "es", "fr")
QUESTION_FIELDS = frozenset(
    {
        "key",
        "question",
        "expected_answer",
        "document",
        "expected_page_number",
        "difficulty",
        "tags",
        "question_language",
        "expected_answer_language",
    }
)
DATASET_FIELDS = frozenset({"documents", "questions"})
DOCUMENT_FIELDS = frozenset({"key", "path"})
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024


class DatasetError(Exception):
    """A dataset file that cannot be used; the message is safe to print."""


@dataclass(frozen=True)
class DatasetDocument:
    key: str
    path: Path
    source: str
    content: bytes = field(repr=False)

    @property
    def filename(self) -> str:
        return self.path.name

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True)
class DatasetQuestion:
    key: str
    source: str
    question: str
    expected_answer: str | None
    document: str | None
    expected_page_number: int | None
    difficulty: str | None
    tags: tuple[str, ...]
    question_language: str | None
    expected_answer_language: str | None


@dataclass(frozen=True)
class Manifest:
    set_name: str
    set_description: str | None
    gate_name: str
    gate_description: str | None
    gate_thresholds: dict[str, float]


@dataclass(frozen=True)
class Dataset:
    documents: tuple[DatasetDocument, ...]
    questions: tuple[DatasetQuestion, ...]


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DatasetError(f"{label}: file not found") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DatasetError(f"{label}: not valid JSON ({exc.__class__.__name__})") from None
    if not isinstance(data, dict):
        raise DatasetError(f"{label}: the top level must be an object")
    return data


def _optional_text(value: object, where: str, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise DatasetError(f"{where}: {name} must be a non-empty string or null")
    return value.strip()


def _required_text(value: object, where: str, name: str) -> str:
    text = _optional_text(value, where, name)
    if text is None:
        raise DatasetError(f"{where}: {name} is required")
    return text


def _choice(value: object, choices: tuple[str, ...], where: str, name: str) -> str | None:
    if value is None:
        return None
    if value not in choices:
        raise DatasetError(f"{where}: {name} must be one of {', '.join(choices)}")
    return str(value)


def load_manifest(root: Path) -> Manifest:
    label = "default/manifest.json"
    data = _read_json(root / "default" / "manifest.json", label)
    evaluation_set = data.get("evaluation_set")
    gate = data.get("quality_gate")
    if not isinstance(evaluation_set, dict) or not isinstance(gate, dict):
        raise DatasetError(f"{label}: evaluation_set and quality_gate must be objects")
    thresholds = gate.get("thresholds", {})
    if not isinstance(thresholds, dict) or not all(
        isinstance(name, str) and isinstance(value, int | float) and not isinstance(value, bool)
        for name, value in thresholds.items()
    ):
        raise DatasetError(f"{label}: quality_gate.thresholds must map names to numbers")
    return Manifest(
        set_name=_required_text(evaluation_set.get("name"), label, "evaluation_set.name"),
        set_description=_optional_text(
            evaluation_set.get("description"), label, "evaluation_set.description"
        ),
        gate_name=_required_text(gate.get("name"), label, "quality_gate.name"),
        gate_description=_optional_text(gate.get("description"), label, "quality_gate.description"),
        gate_thresholds={name: float(value) for name, value in thresholds.items()},
    )


def _load_document(item: object, base: Path, source: str, index: int) -> DatasetDocument:
    where = f"{source}: documents[{index}]"
    if not isinstance(item, dict):
        raise DatasetError(f"{where}: must be an object")
    unknown = sorted(set(item) - DOCUMENT_FIELDS)
    if unknown:
        raise DatasetError(f"{where}: unknown fields {unknown}")
    key = item.get("key")
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise DatasetError(f"{where}: key must match {KEY_PATTERN.pattern}")
    raw_path = _required_text(item.get("path"), f"{source}: document {key!r}", "path")
    path = (base / raw_path).resolve()
    if base.resolve() not in path.parents:
        raise DatasetError(f"{source}: document {key!r} path must stay inside {base.name}/")
    if path.suffix.lower() not in DOCUMENT_SUFFIXES:
        raise DatasetError(
            f"{source}: document {key!r} must be one of {', '.join(DOCUMENT_SUFFIXES)}"
        )
    if not path.is_file():
        raise DatasetError(f"{source}: document {key!r} file not found: {raw_path}")
    content = path.read_bytes()
    if not content or len(content) > MAX_DOCUMENT_BYTES:
        raise DatasetError(f"{source}: document {key!r} must be between 1 byte and 5 MiB")
    return DatasetDocument(key=key, path=path, source=source, content=content)


def _load_question(item: object, source: str, index: int) -> DatasetQuestion:
    where = f"{source}: questions[{index}]"
    if not isinstance(item, dict):
        raise DatasetError(f"{where}: must be an object")
    key = item.get("key")
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise DatasetError(f"{where}: key must match {KEY_PATTERN.pattern}")
    where = f"{source}: question {key!r}"
    unknown = sorted(set(item) - QUESTION_FIELDS)
    if unknown:
        raise DatasetError(f"{where}: unknown fields {unknown}")
    page = item.get("expected_page_number")
    if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
        raise DatasetError(f"{where}: expected_page_number must be a positive integer or null")
    tags = item.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise DatasetError(f"{where}: tags must be a list of non-empty strings")
    document = item.get("document")
    if document is not None and not isinstance(document, str):
        raise DatasetError(f"{where}: document must be a document key or null")
    return DatasetQuestion(
        key=key,
        source=source,
        question=_required_text(item.get("question"), where, "question"),
        # null (or missing) means the answer is not in the documents: a refusal case.
        expected_answer=_optional_text(item.get("expected_answer"), where, "expected_answer"),
        document=document,
        expected_page_number=page,
        difficulty=_choice(item.get("difficulty"), DIFFICULTIES, where, "difficulty"),
        tags=tuple(t.strip() for t in tags),
        question_language=_choice(
            item.get("question_language"), LANGUAGES, where, "question_language"
        ),
        expected_answer_language=_choice(
            item.get("expected_answer_language"), LANGUAGES, where, "expected_answer_language"
        ),
    )


def _load_file(path: Path, root: Path) -> Dataset:
    source = path.relative_to(root).as_posix()
    data = _read_json(path, source)
    unknown = sorted(set(data) - DATASET_FIELDS)
    if unknown:
        raise DatasetError(f"{source}: unknown fields {unknown}")
    documents = data.get("documents", [])
    questions = data.get("questions", [])
    if not isinstance(documents, list) or not isinstance(questions, list):
        raise DatasetError(f"{source}: documents and questions must be lists")
    return Dataset(
        documents=tuple(
            _load_document(item, path.parent, source, index) for index, item in enumerate(documents)
        ),
        questions=tuple(
            _load_question(item, source, index) for index, item in enumerate(questions)
        ),
    )


def dataset_files(root: Path) -> list[Path]:
    """The default dataset first, then ``custom/*.json`` in name order (``*.sample`` skipped)."""
    custom_dir = root / "custom"
    custom = sorted(custom_dir.glob("*.json")) if custom_dir.is_dir() else []
    return [root / "default" / "dataset.json", *custom]


def _unique(kind: str, items: list[tuple[str, str]]) -> None:
    seen: dict[str, str] = {}
    for key, source in items:
        if key in seen:
            raise DatasetError(
                f"duplicate {kind} key {key!r} in {seen[key]} and {source}; keys must be unique"
            )
        seen[key] = source


def load_datasets(root: Path) -> Dataset:
    """Merge every dataset file; fail on duplicate keys or unknown document references."""
    loaded = [_load_file(path, root) for path in dataset_files(root)]
    documents = [document for dataset in loaded for document in dataset.documents]
    questions = [question for dataset in loaded for question in dataset.questions]
    _unique("document", [(d.key, d.source) for d in documents])
    _unique("question", [(q.key, q.source) for q in questions])
    filenames = [(d.filename, d.source) for d in documents]
    _unique("document filename", filenames)
    known = {document.key for document in documents}
    for question in questions:
        if question.document is not None and question.document not in known:
            raise DatasetError(
                f"{question.source}: question {question.key!r} refers to unknown document "
                f"{question.document!r}"
            )
    if not questions:
        raise DatasetError("no questions: add questions to ci/eval/default/dataset.json")
    return Dataset(documents=tuple(documents), questions=tuple(questions))
