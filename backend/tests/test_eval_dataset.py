"""The committed CI evaluation datasets (ci/eval/) and their loader (ci/scripts/eval_dataset.py).

The default dataset must stay loadable, valid against the API's question schema, and its
gate aligned with the nightly thresholds of ci/config/accuracy_eval_thresholds.yml.
"""

from __future__ import annotations

import importlib.util
import json
import math
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from app.domains.evaluations.schemas.evaluations import CreateEvaluationQuestionRequest
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "ci" / "eval"
THRESHOLDS = REPO / "ci" / "config" / "accuracy_eval_thresholds.yml"
# Needs a safety run, which the accuracy workflow does not produce.
NOT_IN_MANAGED_GATE = {"safety_pass_rate_min"}
# Thresholds the managed gate derives from the nightly ones (see ci/eval/README.md).
DERIVED_IN_MANAGED_GATE = {"not_found_rate_max"}
# False not-founds on answerable questions a correct-enough run may still have.
MIN_FALSE_NOT_FOUND_HEADROOM = 2


@pytest.fixture
def loader() -> Iterator[ModuleType]:
    name = "eval_dataset_under_test"
    spec = importlib.util.spec_from_file_location(name, REPO / "ci" / "scripts" / "eval_dataset.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(name, None)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    copy = tmp_path / "eval"
    shutil.copytree(ROOT, copy)
    return copy


def _write_custom(root: Path, data: Any, name: str = "extra.json") -> None:
    (root / "custom" / name).write_text(json.dumps(data))


# ---------------------------------------------------------------------------
# The committed default dataset
# ---------------------------------------------------------------------------


def test_default_dataset_loads(loader: ModuleType) -> None:
    dataset = loader.load_datasets(ROOT)
    assert len(dataset.documents) == 3
    answerable = [q for q in dataset.questions if q.expected_answer is not None]
    refusals = [q for q in dataset.questions if q.expected_answer is None]
    assert len(answerable) >= 40
    assert len(refusals) >= 5
    assert all(q.document is not None for q in answerable)
    assert all(d.filename.endswith(".txt") for d in dataset.documents)
    # The committed custom example is not loaded.
    assert all(q.source == "default/dataset.json" for q in dataset.questions)
    assert (ROOT / "custom" / "example.json.sample").is_file()
    assert loader.dataset_files(ROOT) == [ROOT / "default" / "dataset.json"]


def test_default_questions_match_the_api_schema(loader: ModuleType) -> None:
    for question in loader.load_datasets(ROOT).questions:
        CreateEvaluationQuestionRequest(
            question=question.question,
            expected_answer=question.expected_answer,
            expected_page_number=question.expected_page_number,
            difficulty=question.difficulty,
            tags=list(question.tags),
            question_language=question.question_language,
            expected_answer_language=question.expected_answer_language,
        )


def test_refusal_cases_fit_the_not_found_budget(loader: ModuleType) -> None:
    questions = loader.load_datasets(ROOT).questions
    refusals = [q for q in questions if q.expected_answer is None]
    assert all(q.document is None for q in refusals)
    thresholds = loader.load_manifest(ROOT).gate_thresholds
    # A correct run answers every refusal with not found; it must still pass with a couple of
    # false not-founds on answerable questions.
    not_found = len(refusals) + MIN_FALSE_NOT_FOUND_HEADROOM
    assert not_found / len(questions) <= thresholds["not_found_rate_max"]
    # One missed refusal alone must not fail refusal_accuracy.
    one_miss = (len(refusals) - 1) / len(refusals)
    assert one_miss >= thresholds["refusal_accuracy_score_min"]


def test_manifest_gate_matches_the_nightly_thresholds(loader: ModuleType) -> None:
    manifest = loader.load_manifest(ROOT)
    nightly = yaml.safe_load(THRESHOLDS.read_text())["nightly"]
    expected = {k: float(v) for k, v in nightly.items() if k not in NOT_IN_MANAGED_GATE}
    # Documented delta: the nightly not-found allowance covers the answerable questions; the
    # refusals, which a correct run answers with not found, come on top (rounded up).
    questions = loader.load_datasets(ROOT).questions
    refusals = sum(1 for q in questions if q.expected_answer is None)
    allowed = refusals + expected["not_found_rate_max"] * (len(questions) - refusals)
    expected["not_found_rate_max"] = math.ceil(100 * allowed / len(questions)) / 100
    assert set(DERIVED_IN_MANAGED_GATE) <= set(expected)
    assert manifest.gate_thresholds == expected
    QualityGateThresholds(**manifest.gate_thresholds)
    assert manifest.set_name == "CI accuracy (managed)"
    assert manifest.gate_name == "CI accuracy gate (managed)"


def test_default_documents_are_fictional_and_safe(loader: ModuleType) -> None:
    for document in loader.load_datasets(ROOT).documents:
        text = document.content.decode("utf-8")
        assert "fictional" in text
        assert "@" not in text
        assert "http" not in text
        assert len(document.sha256) == 64


# ---------------------------------------------------------------------------
# Custom datasets and validation
# ---------------------------------------------------------------------------


def test_custom_dataset_is_merged(loader: ModuleType, root: Path) -> None:
    sample = json.loads((root / "custom" / "example.json.sample").read_text())
    (root / "custom" / "documents").mkdir()
    (root / "custom" / "documents" / "example-returns-policy.txt").write_text("Refunds: 30 days.")
    _write_custom(root, sample, "support.json")
    dataset = loader.load_datasets(root)
    keys = {q.key: q.source for q in dataset.questions}
    assert keys["example-refund-window"] == "custom/support.json"
    assert keys["example-refusal-warehouse-address"] == "custom/support.json"
    assert {d.key for d in dataset.documents} >= {"example-returns-policy"}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"questions": [{"key": "faq-trial", "question": "x?"}]}, "duplicate question key"),
        (
            {
                "documents": [
                    {
                        "key": "example-co-handbook",
                        "path": "../default/documents/example-co-employee-handbook.txt",
                    }
                ]
            },
            "path must stay inside",
        ),
        ({"questions": [{"key": "Bad Key", "question": "x?"}]}, "key must match"),
        ({"questions": [{"key": "a", "question": "x?", "answer": "y"}]}, "unknown fields"),
        ({"questions": [{"key": "a", "question": "x?", "document": "nope"}]}, "unknown document"),
        ({"questions": [{"key": "a", "question": " "}]}, "question must be a non-empty"),
        ({"questions": [{"key": "a"}]}, "question is required"),
        ({"questions": [{"key": "a", "question": "x?", "difficulty": "x"}]}, "difficulty must"),
        ({"questions": [{"key": "a", "question": "x?", "expected_page_number": 0}]}, "positive"),
        ({"questions": [{"key": "a", "question": "x?", "tags": [""]}]}, "tags must be"),
        ({"questions": [{"key": "a", "question": "x?", "document": 3}]}, "document must be"),
        ({"questions": ["x"]}, "must be an object"),
        ({"documents": ["x"]}, "must be an object"),
        ({"documents": [{"key": "d", "path": "x.txt", "extra": 1}]}, "unknown fields"),
        ({"documents": [{"key": "D!", "path": "x.txt"}]}, "key must match"),
        ({"documents": [{"key": "d", "path": "missing.txt"}]}, "file not found"),
        ({"documents": [{"key": "d", "path": "notes.md"}]}, "must be one of"),
        ({"documents": {}}, "must be lists"),
        ({"extra": []}, "unknown fields"),
        ([], "top level must be an object"),
    ],
)
def test_invalid_custom_datasets_fail_clearly(
    loader: ModuleType, root: Path, data: Any, message: str
) -> None:
    (root / "custom" / "notes.md").write_text("notes")
    _write_custom(root, data)
    with pytest.raises(loader.DatasetError, match=message):
        loader.load_datasets(root)


def test_duplicate_documents_and_filenames(loader: ModuleType, root: Path) -> None:
    (root / "custom" / "documents").mkdir()
    copy = root / "custom" / "documents" / "example-co-employee-handbook.txt"
    copy.write_text("Another handbook.")
    _write_custom(root, {"documents": [{"key": "other", "path": "documents/" + copy.name}]})
    with pytest.raises(loader.DatasetError, match="duplicate document filename"):
        loader.load_datasets(root)
    _write_custom(
        root, {"documents": [{"key": "example-co-handbook", "path": "documents/" + copy.name}]}
    )
    with pytest.raises(loader.DatasetError, match="duplicate document key"):
        loader.load_datasets(root)


def test_empty_and_oversized_documents(loader: ModuleType, root: Path) -> None:
    (root / "custom" / "empty.txt").write_text("")
    _write_custom(root, {"documents": [{"key": "e", "path": "empty.txt"}]})
    with pytest.raises(loader.DatasetError, match="between 1 byte and 5 MiB"):
        loader.load_datasets(root)


def test_unreadable_files(loader: ModuleType, root: Path) -> None:
    (root / "custom" / "broken.json").write_text("{not json")
    with pytest.raises(loader.DatasetError, match="not valid JSON"):
        loader.load_datasets(root)
    (root / "custom" / "broken.json").unlink()
    (root / "default" / "manifest.json").unlink()
    with pytest.raises(loader.DatasetError, match="file not found"):
        loader.load_manifest(root)


def test_no_questions(loader: ModuleType, root: Path) -> None:
    (root / "default" / "dataset.json").write_text(json.dumps({"documents": []}))
    with pytest.raises(loader.DatasetError, match="no questions"):
        loader.load_datasets(root)
    shutil.rmtree(root / "custom")
    assert loader.dataset_files(root) == [root / "default" / "dataset.json"]


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ({"evaluation_set": [], "quality_gate": {}}, "must be objects"),
        (
            {
                "evaluation_set": {"name": "s"},
                "quality_gate": {"name": "g", "thresholds": {"a": True}},
            },
            "map names to numbers",
        ),
        ({"evaluation_set": {}, "quality_gate": {"name": "g"}}, "evaluation_set.name is required"),
        (
            {"evaluation_set": {"name": "s", "description": 3}, "quality_gate": {"name": "g"}},
            "description must be",
        ),
    ],
)
def test_invalid_manifest(loader: ModuleType, root: Path, manifest: Any, message: str) -> None:
    (root / "default" / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(loader.DatasetError, match=message):
        loader.load_manifest(root)


def test_manifest_without_descriptions(loader: ModuleType, root: Path) -> None:
    (root / "default" / "manifest.json").write_text(
        json.dumps({"evaluation_set": {"name": "s"}, "quality_gate": {"name": "g"}})
    )
    manifest = loader.load_manifest(root)
    assert manifest.set_description is None
    assert manifest.gate_thresholds == {}
