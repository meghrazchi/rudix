"""Import and export of the question rules of a dataset (1.8.0, R18-04).

``parse_rule_fields`` reads the additive fields of one imported row (JSON object or CSV row):
``expected_sources``, ``expected_document_id``, ``expected_behavior``, ``required_facts``,
``forbidden_content``, ``weight`` and ``split``. In CSV a list cell is a JSON array or values
separated by ``|``; ``expected_sources`` is a JSON array. ``export_questions`` writes the same
columns back, so an export can be imported again.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any
from uuid import UUID

from app.domains.evaluations.question_rules import (
    BEHAVIORS,
    SPLITS,
    ExpectedSource,
    clean_text_list,
    effective_sources,
    parse_sources,
    question_to_snapshot,
)

MAX_WEIGHT = 1000.0  # the same cap as the API schemas
CSV_COLUMNS = (
    "question",
    "expected_answer",
    "expected_document_id",
    "expected_page_number",
    "expected_sources",
    "expected_behavior",
    "required_facts",
    "forbidden_content",
    "difficulty",
    "tags",
    "weight",
    "split",
    "question_language",
    "expected_answer_language",
    "source_language",
)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _list_cell(value: Any) -> list[Any] | None:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, list) else None
        return [part for part in (piece.strip() for piece in text.split("|")) if part]
    return None


def _parse_sources_cell(value: Any) -> tuple[list[ExpectedSource] | None, str | None]:
    if _is_blank(value):
        return None, None
    raw = _list_cell(value)
    if raw is None or any(not isinstance(item, dict) for item in raw):
        return None, "expected_sources must be a list of objects"
    if not raw:
        return None, None  # an empty list (an export of a question without sources) sets nothing
    sources = parse_sources(raw)
    if len(sources) != len(raw):
        return None, "expected_sources has an entry without document, page or chunk"
    return sources, None


def parse_rule_fields(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The rule fields of one import row and the problems found (the row is skipped on any)."""
    fields: dict[str, Any] = {}
    problems: list[str] = []
    sources, problem = _parse_sources_cell(row.get("expected_sources"))
    if problem:
        problems.append(problem)
    raw_document = row.get("expected_document_id")
    if not _is_blank(raw_document):
        try:
            document_id = UUID(str(raw_document).strip())
        except ValueError:
            problems.append("expected_document_id is not a valid id")
        else:
            fields["expected_document_id"] = document_id
    if sources is not None:
        fields["expected_sources"] = sources
    behavior = row.get("expected_behavior")
    if not _is_blank(behavior):
        if str(behavior).strip().lower() in BEHAVIORS:
            fields["expected_behavior"] = str(behavior).strip().lower()
        else:
            problems.append("expected_behavior must be answer, refuse or clarify")
    split = row.get("split")
    if not _is_blank(split):
        if str(split).strip().lower() in SPLITS:
            fields["split"] = str(split).strip().lower()
        else:
            problems.append("split must be dev or test")
    weight = row.get("weight")
    if not _is_blank(weight):
        try:
            parsed_weight = float(str(weight).strip())
        except ValueError:
            parsed_weight = 0.0
        if 0 < parsed_weight <= MAX_WEIGHT:
            fields["weight"] = parsed_weight
        else:
            problems.append("weight must be a positive number up to 1000")
    for name in ("required_facts", "forbidden_content"):
        cell = row.get(name)
        if _is_blank(cell):
            continue
        items = _list_cell(cell)
        if items == []:
            continue
        cleaned = clean_text_list(items) if items is not None else None
        if cleaned is None:
            problems.append(f"{name} must be a list of text values")
        else:
            fields[name] = cleaned
    return fields, problems


def referenced_document_ids(fields: dict[str, Any]) -> list[UUID]:
    """Documents an imported row refers to (for the organization check)."""
    found: list[UUID] = []
    document_id = fields.get("expected_document_id")
    if isinstance(document_id, UUID):
        found.append(document_id)
    for source in fields.get("expected_sources") or []:
        if source.document_id is not None and source.document_id not in found:
            found.append(source.document_id)
    return found


def collect_import_document_ids(rows: list[dict[str, Any]]) -> set[UUID]:
    """Every document id mentioned by the rows that parse (for one lookup before import)."""
    ids: set[UUID] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        fields, _problems = parse_rule_fields(row)
        ids.update(referenced_document_ids(fields))
    return ids


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: Any) -> Any:
    """A text cell that a spreadsheet would run as a formula gets a leading apostrophe."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def csv_unescape(value: str) -> str:
    """The inverse of ``csv_safe``: one apostrophe in front of a formula prefix is dropped."""
    if value.startswith("'") and value[1:].startswith(_FORMULA_PREFIXES):
        return value[1:]
    return value


def parse_import_rows(raw_data: str, fmt: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The rows of an import payload (JSON array or CSV, at most 1000 CSV rows) and errors."""
    if fmt == "json":
        try:
            parsed = json.loads(raw_data)
        except json.JSONDecodeError as exc:
            return [], [f"JSON parse error: {exc}"]
        return (parsed if isinstance(parsed, list) else []), []
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    reader = csv.DictReader(io.StringIO(raw_data))
    for i, row in enumerate(reader, start=2):
        rows.append({k: csv_unescape((v or "").strip()) for k, v in row.items() if k is not None})
        if i > 1001:
            errors.append("Import limited to 1000 rows per request")
            break
    return rows, errors


def question_to_export_row(question: Any) -> dict[str, Any]:
    entry = question_to_snapshot(question)
    metadata = entry["metadata"]
    tags = metadata.get("tags") if isinstance(metadata.get("tags"), list) else []
    return {
        "question": entry["question"],
        "expected_answer": entry["expected_answer"],
        "expected_document_id": entry["expected_document_id"],
        "expected_page_number": entry["expected_page_number"],
        "expected_sources": [s.to_json() for s in effective_sources(question)],
        "expected_behavior": entry["expected_behavior"],
        "required_facts": list(entry["required_facts"] or []),
        "forbidden_content": list(entry["forbidden_content"] or []),
        "difficulty": entry["difficulty"],
        "tags": [tag for tag in tags if isinstance(tag, str)],
        "weight": entry["weight"],
        "split": entry["split"],
        "question_language": entry["question_language"],
        "expected_answer_language": entry["expected_answer_language"],
        "source_language": entry["source_language"],
    }


def export_questions(questions: list[Any], fmt: str) -> str:
    """JSON array or CSV text of the questions with every rule field (importable again)."""
    rows = [question_to_export_row(question) for question in questions]
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        cells: dict[str, Any] = {}
        for name in CSV_COLUMNS:
            value = row[name]
            if name in ("required_facts", "forbidden_content", "expected_sources"):
                cells[name] = json.dumps(value, ensure_ascii=False) if value else ""
            elif name == "tags":
                cells[name] = ",".join(value)
            else:
                cells[name] = "" if value is None else value
        writer.writerow({name: csv_safe(cell) for name, cell in cells.items()})
    return buffer.getvalue()
