"""ci/scripts/eval_bootstrap.py: the CI evaluation bootstrap against a fake Rudix API.

The script talks to a deployed API through urllib; these tests replace
``urllib.request.urlopen`` with an in-memory fake of the routes it calls and never open a
socket. They cover creating everything from scratch, an idempotent second run (no writes,
no publish), questions added in the UI, custom datasets, override IDs, resolve-only mode,
ingestion failures, and that no token or document text reaches the output.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "ci" / "scripts"
DATASET_ROOT = REPO / "ci" / "eval"
API = "https://staging.example.test/api/v1"
TOKEN = "svc_test_token"
DOCS_TOKEN = "rudix_test_token"
SET_NAME = "CI accuracy (managed)"
GATE_NAME = "CI accuracy gate (managed)"
# A line of the default handbook: document text must never be printed.
DOCUMENT_LINE = "The standard working week at Example Co is 38 hours."
_NO_HEADERS: Any = {}


_SIBLINGS = ("eval_api", "eval_dataset", "eval_documents")


@pytest.fixture
def bootstrap() -> Iterator[ModuleType]:
    sys.path.insert(0, str(SCRIPTS))
    name = "eval_bootstrap_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / "eval_bootstrap.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve their annotations through sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(name, None)
    for sibling in _SIBLINGS:
        sys.modules.pop(sibling, None)
    sys.path.remove(str(SCRIPTS))


class _Response(io.BytesIO):
    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class FakeRudix:
    """The evaluation-set, question, gate, and document routes of one organisation."""

    def __init__(self) -> None:
        self.sets: dict[str, dict[str, Any]] = {}
        self.questions: dict[str, dict[str, Any]] = {}
        self.gates: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.tokens: list[str] = []
        self.upload_bodies: list[bytes] = []
        # Statuses a document reports on its next polls; then ``indexed``.
        self.status_script: list[str] = []
        self.upload_error: tuple[int, str] | None = None
        self.delete_error: tuple[int, str] | None = None

    # -- helpers ----------------------------------------------------------

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0] != "GET"]

    def add_set(self, name: str, *, status: str = "draft", description: str | None = None) -> str:
        set_id = str(uuid4())
        self.sets[set_id] = {
            "evaluation_set_id": set_id,
            "name": name,
            "description": description,
            "status": status,
        }
        return set_id

    def add_question(self, set_id: str, **fields: Any) -> str:
        question_id = str(uuid4())
        self.questions[question_id] = {
            "evaluation_question_id": question_id,
            "evaluation_set_id": set_id,
            "question": "Added in the UI?",
            "expected_answer": None,
            "expected_document_id": None,
            "expected_page_number": None,
            "difficulty": None,
            "question_language": None,
            "expected_answer_language": None,
            "tags": [],
            "metadata": {},
            **fields,
        }
        return question_id

    def add_gate(self, name: str) -> str:
        gate_id = str(uuid4())
        self.gates[gate_id] = {"quality_gate_id": gate_id, "name": name, "thresholds": {}}
        return gate_id

    def set_questions(self, set_id: str) -> list[dict[str, Any]]:
        return [q for q in self.questions.values() if q["evaluation_set_id"] == set_id]

    # -- transport --------------------------------------------------------

    def urlopen(self, request: Any, timeout: int = 0) -> _Response:
        del timeout
        method = request.get_method()
        parsed = urllib.parse.urlsplit(request.full_url)
        assert parsed.geturl().startswith(API)
        path = parsed.path[len(urllib.parse.urlsplit(API).path) :]
        query = dict(urllib.parse.parse_qsl(parsed.query))
        self.calls.append((method, path))
        self.tokens.append(request.get_header("Authorization"))
        body = request.data
        status, payload = self.route(method, path, query, body)
        if status >= 400:
            raise urllib.error.HTTPError(
                request.full_url,
                status,
                "error",
                _NO_HEADERS,
                io.BytesIO(json.dumps({"detail": payload}).encode()),
            )
        return _Response(json.dumps(payload).encode() if payload is not None else b"")

    @staticmethod
    def _page(items: list[dict[str, Any]], query: dict[str, str]) -> dict[str, Any]:
        limit = int(query.get("limit", 20))
        offset = int(query.get("offset", 0))
        return {"items": items[offset : offset + limit], "total": len(items), "limit": limit}

    def route(
        self, method: str, path: str, query: dict[str, str], body: bytes | None
    ) -> tuple[int, Any]:
        data = json.loads(body) if body and body[:1] == b"{" else None
        if path == "/evaluation-sets" and method == "GET":
            return 200, self._page(list(self.sets.values()), query)
        if path == "/evaluation-sets" and method == "POST":
            set_id = self.add_set(data["name"], description=data.get("description"))
            return 201, self.sets[set_id]
        match = re.fullmatch(r"/evaluation-sets/([^/]+)(/.*)?", path)
        if match:
            set_id, rest = match.group(1), match.group(2) or ""
            if set_id not in self.sets:
                return 404, "Evaluation set not found"
            if rest == "" and method == "PATCH":
                self.sets[set_id].update(data)
                return 200, self.sets[set_id]
            if rest == "/publish" and method == "POST":
                self.sets[set_id]["status"] = "published"
                return 200, {"evaluation_set_id": set_id, "version_number": 1}
            if rest == "/questions" and method == "GET":
                return 200, self._page(self.set_questions(set_id), query)
            if rest == "/questions" and method == "POST":
                question_id = self.add_question(set_id, **data)
                return 201, self.questions[question_id]
            question = re.fullmatch(r"/questions/([^/]+)", rest)
            if question and question.group(1) in self.questions:
                question_id = question.group(1)
                if method == "DELETE":
                    del self.questions[question_id]
                    return 204, None
                if method == "PATCH":
                    stored = self.questions[question_id]
                    for key, value in data.items():
                        if key == "metadata":
                            stored["metadata"] = {**stored["metadata"], **value}
                        elif key == "expected_document_id" and value == "":
                            stored[key] = None
                        else:
                            stored[key] = value
                    return 200, stored
        if path == "/quality-gates" and method == "GET":
            return 200, self._page(list(self.gates.values()), query)
        if path == "/quality-gates" and method == "POST":
            gate_id = self.add_gate(data["name"])
            self.gates[gate_id].update(data)
            return 201, self.gates[gate_id]
        gate = re.fullmatch(r"/quality-gates/([^/]+)", path)
        if gate and method == "GET":
            found = self.gates.get(urllib.parse.unquote(gate.group(1)))
            return (200, found) if found else (404, "Quality gate not found")
        if path == "/documents" and method == "GET":
            items = [d for d in self.documents.values() if query["search"] in d["filename"]]
            return 200, {"items": items, "total": None}
        if path == "/documents/upload" and method == "POST":
            if self.upload_error:
                return self.upload_error
            assert body is not None
            self.upload_bodies.append(body)
            filename = re.search(rb'filename="([^"]+)"', body).group(1).decode()  # type: ignore[union-attr]
            tags = re.search(rb'name="tags"\r\n\r\n([^\r]+)\r\n', body).group(1).decode()  # type: ignore[union-attr]
            document_id = str(uuid4())
            self.documents[document_id] = {
                "document_id": document_id,
                "filename": filename,
                "status": "uploaded",
                "tags": tags.split(","),
            }
            return 201, {"document_id": document_id, "filename": filename, "status": "uploaded"}
        delete_match = re.fullmatch(r"/documents/([^/]+)", path)
        if delete_match and method == "DELETE":
            if self.delete_error:
                return self.delete_error
            if delete_match.group(1) not in self.documents:
                return 404, "Document not found"
            self.documents[delete_match.group(1)]["status"] = "delete_requested"
            return 202, {"document_id": delete_match.group(1), "status": "delete_requested"}
        status_match = re.fullmatch(r"/documents/([^/]+)/status", path)
        if status_match and method == "GET":
            document = self.documents[status_match.group(1)]
            if document["status"] != "indexed":
                document["status"] = self.status_script.pop(0) if self.status_script else "indexed"
            return 200, {"document_id": document["document_id"], "status": document["status"]}
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeRudix:
    api = FakeRudix()
    monkeypatch.setattr("urllib.request.urlopen", api.urlopen)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    return api


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("RUDIX_API_BASE_URL", API + "/")
    monkeypatch.setenv("RUDIX_API_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("EVAL_INGEST_POLL_INTERVAL_SEC", "0")
    for name in (
        "RUDIX_DOCUMENTS_API_TOKEN",
        "ACCURACY_EVAL_SET_ID",
        "QUALITY_GATE_ID",
        "ACCURACY_EVAL_SET_NAME",
        "QUALITY_GATE_NAME",
        "EVAL_DATASET_DIR",
        "EVAL_BOOTSTRAP_MODE",
        "EVAL_BOOTSTRAP_ALLOW_MISSING",
        "EVAL_INGEST_TIMEOUT_SEC",
        "EVALUATION_RUN_ID",
        "SAFETY_EVAL_RUN_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _outputs(tmp_path: Path, name: str = "output") -> dict[str, str]:
    path = tmp_path / name
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def _run(bootstrap: ModuleType, *argv: str) -> int:
    with pytest.raises(SystemExit) as exit_info:
        sys.argv = ["eval_bootstrap.py", *argv]
        bootstrap.main()
    return int(exit_info.value.code or 0)


def _copy_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "eval"
    shutil.copytree(DATASET_ROOT, root)
    monkeypatch.setenv("EVAL_DATASET_DIR", str(root))
    return root


def _default_dataset() -> dict[str, Any]:
    return json.loads((DATASET_ROOT / "default" / "dataset.json").read_text())


def _assert_safe(output: str) -> None:
    assert TOKEN not in output
    assert DOCS_TOKEN not in output
    assert DOCUMENT_LINE not in output


# ---------------------------------------------------------------------------
# Sync mode
# ---------------------------------------------------------------------------


def test_creates_everything_from_scratch(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(bootstrap) == 0

    dataset = _default_dataset()
    assert len(fake.documents) == len(dataset["documents"])
    assert all(d["status"] == "indexed" for d in fake.documents.values())
    assert all("ci-eval" in d["tags"] for d in fake.documents.values())
    [evaluation_set] = fake.sets.values()
    assert evaluation_set["name"] == SET_NAME
    assert evaluation_set["status"] == "published"
    questions = fake.set_questions(evaluation_set["evaluation_set_id"])
    assert len(questions) == len(dataset["questions"])
    by_key = {q["metadata"]["ci_key"]: q for q in questions}
    handbook = next(
        d["document_id"]
        for d in fake.documents.values()
        if d["filename"] == "example-co-employee-handbook.txt"
    )
    assert by_key["handbook-working-week"]["expected_document_id"] == handbook
    assert "ci-managed" in by_key["handbook-working-week"]["tags"]
    assert by_key["handbook-working-week"]["metadata"]["ci_source"] == "default/dataset.json"
    refusal = by_key["refusal-stock-price"]
    assert "expected_answer" not in refusal or refusal["expected_answer"] is None
    [gate] = fake.gates.values()
    assert gate["name"] == GATE_NAME
    manifest = json.loads((DATASET_ROOT / "default" / "manifest.json").read_text())
    assert gate["thresholds"] == manifest["quality_gate"]["thresholds"]
    # Documents come first: nothing is created before they are indexed.
    first_set_write = fake.writes.index(("POST", "/evaluation-sets"))
    assert all(call == ("POST", "/documents/upload") for call in fake.writes[:first_set_write])

    outputs = _outputs(env)
    assert outputs == {
        "resolved": "true",
        "changed": "true",
        "evaluation_set_id": evaluation_set["evaluation_set_id"],
        "quality_gate_id": gate["quality_gate_id"],
    }
    assert _outputs(env, "env") == {
        "ACCURACY_EVAL_SET_ID": evaluation_set["evaluation_set_id"],
        "QUALITY_GATE_ID": gate["quality_gate_id"],
    }
    captured = capsys.readouterr()
    _assert_safe(captured.out + captured.err)
    assert all(token == f"Bearer {TOKEN}" for token in fake.tokens)


def test_second_run_makes_no_writes_and_does_not_publish(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(bootstrap) == 0
    first = _outputs(env)
    (env / "output").unlink()
    fake.calls.clear()

    assert _run(bootstrap) == 0
    assert fake.writes == []
    second = _outputs(env)
    assert second["changed"] == "false"
    assert second["evaluation_set_id"] == first["evaluation_set_id"]
    assert second["quality_gate_id"] == first["quality_gate_id"]
    assert "not published again" in capsys.readouterr().out


def test_preserves_ui_questions_and_syncs_owned_ones(
    bootstrap: ModuleType, fake: FakeRudix, env: Path
) -> None:
    assert _run(bootstrap) == 0
    set_id = next(iter(fake.sets))
    ui_question = fake.add_question(set_id, question="Added by a person?", tags=["manual"])
    by_key = {q["metadata"]["ci_key"]: q for q in fake.set_questions(set_id) if q["metadata"]}
    # A repo question removed later, an edited one, and one whose answer must be cleared.
    fake.add_question(set_id, metadata={"ci_key": "gone-from-repo", "ci_source": "x"})
    by_key["faq-trial"]["question"] = "Edited by hand?"
    by_key["faq-export"]["expected_answer"] = None
    by_key["refusal-ceo-name"]["expected_answer"] = "Someone"
    fake.calls.clear()

    assert _run(bootstrap) == 0

    assert ui_question in fake.questions
    keys = {q["metadata"].get("ci_key") for q in fake.set_questions(set_id)}
    assert "gone-from-repo" not in keys
    current = {q["metadata"].get("ci_key"): q for q in fake.set_questions(set_id)}
    dataset = {q["key"]: q for q in _default_dataset()["questions"]}
    assert current["faq-trial"]["question"] == dataset["faq-trial"]["question"]
    assert current["faq-export"]["expected_answer"] == dataset["faq-export"]["expected_answer"]
    assert current["refusal-ceo-name"].get("expected_answer") is None
    assert ("POST", f"/evaluation-sets/{set_id}/publish") in fake.writes
    assert _outputs(env)["changed"] == "true"


def test_republishes_a_draft_set_and_restores_its_description(
    bootstrap: ModuleType, fake: FakeRudix, env: Path
) -> None:
    assert _run(bootstrap) == 0
    evaluation_set = next(iter(fake.sets.values()))
    evaluation_set["status"] = "draft"
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert fake.writes == [
        ("POST", f"/evaluation-sets/{evaluation_set['evaluation_set_id']}/publish")
    ]

    # A description change alone is written back in place, without a new version.
    evaluation_set["description"] = "Changed in the UI"
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert fake.writes == [("PATCH", f"/evaluation-sets/{evaluation_set['evaluation_set_id']}")]
    assert _outputs(env)["changed"] == "false"


def test_removes_copies_of_owned_questions_and_clears_documents(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy_dataset(env, monkeypatch)
    assert _run(bootstrap) == 0
    set_id = next(iter(fake.sets))
    fake.add_question(set_id, metadata={"ci_key": "faq-trial", "ci_source": "copy"})
    dataset = json.loads((root / "default" / "dataset.json").read_text())
    for question in dataset["questions"]:
        if question["key"] == "faq-plans":
            del question["document"]
    (root / "default" / "dataset.json").write_text(json.dumps(dataset))

    assert _run(bootstrap) == 0
    current = [q for q in fake.set_questions(set_id) if q["metadata"].get("ci_key") == "faq-trial"]
    assert len(current) == 1
    plans = next(
        q for q in fake.set_questions(set_id) if q["metadata"].get("ci_key") == "faq-plans"
    )
    assert plans["expected_document_id"] is None


def test_merges_custom_datasets(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy_dataset(env, monkeypatch)
    (root / "custom" / "docs").mkdir()
    (root / "custom" / "docs" / "team-notes.txt").write_text("The team meets on Tuesdays.\n")
    (root / "custom" / "team.json").write_text(
        json.dumps(
            {
                "documents": [{"key": "team-notes", "path": "docs/team-notes.txt"}],
                "questions": [
                    {
                        "key": "team-meeting-day",
                        "question": "When does the team meet?",
                        "expected_answer": "On Tuesdays.",
                        "document": "team-notes",
                    },
                    {
                        "key": "team-handbook-hours",
                        "question": "How long is the working week?",
                        "expected_answer": "38 hours.",
                        "document": "example-co-handbook",
                        "expected_page_number": 1,
                    },
                ],
            }
        )
    )

    assert _run(bootstrap) == 0
    set_id = next(iter(fake.sets))
    sources = {
        q["metadata"]["ci_key"]: q["metadata"]["ci_source"] for q in fake.set_questions(set_id)
    }
    assert sources["team-meeting-day"] == "custom/team.json"
    assert sources["team-handbook-hours"] == "custom/team.json"
    assert len(sources) == len(_default_dataset()["questions"]) + 2
    assert any(d["filename"] == "team-notes.txt" for d in fake.documents.values())
    # The committed example is a .sample file and is never loaded.
    assert "example-refund-window" not in sources


def test_duplicate_keys_fail_clearly(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _copy_dataset(env, monkeypatch)
    (root / "custom" / "dup.json").write_text(
        json.dumps({"questions": [{"key": "faq-trial", "question": "Again?"}]})
    )
    assert _run(bootstrap) == 1
    err = capsys.readouterr().err
    assert "duplicate question key 'faq-trial'" in err
    assert "default/dataset.json" in err and "custom/dup.json" in err
    assert fake.calls == []


def test_both_override_ids_make_no_requests(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With both IDs set, a token with only evaluations:run and quality_gates:run works:
    the IDs are passed through without any request (nor any dataset file read)."""
    monkeypatch.setenv("ACCURACY_EVAL_SET_ID", "set-from-secret")
    monkeypatch.setenv("QUALITY_GATE_ID", "gate-from-secret")
    monkeypatch.setenv("EVAL_DATASET_DIR", str(env / "does-not-exist"))

    assert _run(bootstrap) == 0
    assert fake.calls == []
    assert _outputs(env) == {
        "resolved": "true",
        "changed": "false",
        "evaluation_set_id": "set-from-secret",
        "quality_gate_id": "gate-from-secret",
    }


def test_set_override_alone_manages_only_the_gate(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ACCURACY_EVAL_SET_ID", "set-from-secret")
    assert _run(bootstrap) == 0
    assert {path.split("?")[0] for _, path in fake.calls} == {"/quality-gates"}
    assert fake.documents == {} and fake.sets == {}
    [gate] = fake.gates.values()
    assert _outputs(env)["evaluation_set_id"] == "set-from-secret"
    assert _outputs(env)["quality_gate_id"] == gate["quality_gate_id"]


def test_gate_override_alone_manages_only_the_set(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QUALITY_GATE_ID", "gate-from-secret")
    assert _run(bootstrap) == 0
    assert not any(path.startswith("/quality-gates") for _, path in fake.calls)
    assert fake.gates == {}
    [evaluation_set] = fake.sets.values()
    assert evaluation_set["status"] == "published"
    assert _outputs(env)["quality_gate_id"] == "gate-from-secret"


def test_custom_names_and_duplicate_names(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ACCURACY_EVAL_SET_NAME", "Nightly set")
    monkeypatch.setenv("QUALITY_GATE_NAME", "Nightly gate")
    assert _run(bootstrap) == 0
    assert [s["name"] for s in fake.sets.values()] == ["Nightly set"]
    assert [g["name"] for g in fake.gates.values()] == ["Nightly gate"]

    fake.add_set("Nightly set")
    assert _run(bootstrap) == 1
    assert "2 evaluation sets are named 'Nightly set'" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


def test_documents_token_is_used_for_document_calls(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUDIX_DOCUMENTS_API_TOKEN", f"Bearer {DOCS_TOKEN}")
    assert _run(bootstrap) == 0
    for (_, path), token in zip(fake.calls, fake.tokens, strict=True):
        expected = DOCS_TOKEN if path.startswith("/documents") else TOKEN
        assert token == f"Bearer {expected}", path


def test_reuses_documents_still_processing(
    bootstrap: ModuleType, fake: FakeRudix, env: Path
) -> None:
    fake.status_script = ["processing", "processing"]
    assert _run(bootstrap) == 0
    uploads = len(fake.upload_bodies)
    for document in fake.documents.values():
        document["status"] = "processing"
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert len(fake.upload_bodies) == uploads
    assert all(d["status"] == "indexed" for d in fake.documents.values())


def test_changed_document_content_is_uploaded_again(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy_dataset(env, monkeypatch)
    assert _run(bootstrap) == 0
    path = root / "default" / "documents" / "example-co-orbit-planner-faq.txt"
    path.write_text(path.read_text() + "\nA new paragraph.\n")
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert fake.writes.count(("POST", "/documents/upload")) == 1
    assert ("POST", f"/evaluation-sets/{next(iter(fake.sets))}/publish") in fake.writes
    faq = [d for d in fake.documents.values() if d["filename"] == path.name]
    assert sorted(d["status"] for d in faq) == ["delete_requested", "indexed"]
    old = next(d for d in faq if d["status"] == "delete_requested")
    # The delete comes after the new version is indexed.
    delete = fake.calls.index(("DELETE", f"/documents/{old['document_id']}"))
    new = next(d for d in faq if d is not old)
    assert ("GET", f"/documents/{new['document_id']}/status") in fake.calls[:delete]


def test_only_ci_tagged_documents_are_superseded(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hand_made = str(uuid4())
    fake.documents[hand_made] = {
        "document_id": hand_made,
        "filename": "example-co-employee-handbook.txt",
        "status": "indexed",
        "tags": ["ci-eval", "handbook"],
    }
    stale = str(uuid4())
    fake.documents[stale] = {
        "document_id": stale,
        "filename": "example-co-employee-handbook.txt",
        "status": "indexed",
        "tags": ["ci-eval", "ci-eval-sha256:" + "0" * 32],
    }
    fake.delete_error = (403, "API key does not have the required scopes")
    assert _run(bootstrap) == 0
    assert fake.writes.count(("DELETE", f"/documents/{stale}")) == 1
    assert ("DELETE", f"/documents/{hand_made}") not in fake.writes
    out = capsys.readouterr().out
    assert "::warning::" in out and stale in out and "403" in out

    fake.delete_error = None
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert fake.writes == [("DELETE", f"/documents/{stale}")]
    assert fake.documents[hand_made]["status"] == "indexed"


def test_superseded_document_already_gone_is_fine(
    bootstrap: ModuleType, fake: FakeRudix, env: Path
) -> None:
    stale = str(uuid4())
    fake.documents[stale] = {
        "document_id": stale,
        "filename": "example-co-employee-handbook.txt",
        "status": "indexed",
        "tags": ["ci-eval-sha256:" + "1" * 32],
    }
    fake.delete_error = (404, "Document not found")
    assert _run(bootstrap) == 0


def test_rejected_documents_token_is_explained(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def reject(method: str, path: str, *_: Any) -> tuple[int, Any]:
        return 401, "Invalid token"

    monkeypatch.setattr(fake, "route", reject)
    assert _run(bootstrap) == 1
    err = capsys.readouterr().err
    assert "delete the RUDIX_DOCUMENTS_API_TOKEN secret" in err
    _assert_safe(err)


@pytest.mark.parametrize("status", ["failed", "quarantined", "deleted"])
def test_failed_ingestion_fails_clearly(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    capsys: pytest.CaptureFixture[str],
    status: str,
) -> None:
    fake.status_script = [status]
    assert _run(bootstrap) == 1
    err = capsys.readouterr().err
    assert f"ended with status {status}" in err
    _assert_safe(err)
    assert fake.sets == {}


def test_previously_failed_document_fails_clearly(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(bootstrap) == 0
    next(iter(fake.documents.values()))["status"] = "failed"
    assert _run(bootstrap) == 1
    assert "Delete it in the UI" in capsys.readouterr().err


def test_ingestion_timeout(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("EVAL_INGEST_TIMEOUT_SEC", "0")
    fake.status_script = ["processing"] * 10
    assert _run(bootstrap) == 1
    assert "Timed out after 0s waiting for indexing" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (403, "A service-account token cannot upload documents"),
        (409, "already exists without the CI tags"),
        (500, "Uploading example-co-employee-handbook.txt failed (500): boom"),
    ],
)
def test_upload_refusals_are_explained(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    capsys: pytest.CaptureFixture[str],
    status: int,
    message: str,
) -> None:
    fake.upload_error = (status, "boom")
    assert _run(bootstrap) == 1
    err = capsys.readouterr().err
    assert message in err
    _assert_safe(err)


def test_permission_errors_point_at_the_scopes(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(*_: Any) -> tuple[int, Any]:
        return 403, "Token does not have the required scopes"

    monkeypatch.setattr(fake, "route", refuse)
    assert _run(bootstrap) == 1
    err = capsys.readouterr().err
    assert "Token does not have the required scopes" in err
    assert "evaluations:manage" in err


# ---------------------------------------------------------------------------
# Resolve-only mode
# ---------------------------------------------------------------------------


def test_resolve_only_finds_ids_without_writes(
    bootstrap: ModuleType, fake: FakeRudix, env: Path
) -> None:
    set_id = fake.add_set(SET_NAME)
    gate_id = fake.add_gate(GATE_NAME)
    assert _run(bootstrap, "--resolve-only") == 0
    assert fake.writes == []
    assert all(
        path.split("?")[0] in {"/evaluation-sets", "/quality-gates"} for _, path in fake.calls
    )
    assert _outputs(env)["evaluation_set_id"] == set_id
    assert _outputs(env, "env") == {"ACCURACY_EVAL_SET_ID": set_id, "QUALITY_GATE_ID": gate_id}


def test_resolve_only_keeps_override_ids(
    bootstrap: ModuleType, fake: FakeRudix, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_id = fake.add_set(SET_NAME)
    monkeypatch.setenv("QUALITY_GATE_ID", "gate-from-secret")
    monkeypatch.setenv("EVAL_BOOTSTRAP_MODE", "resolve")
    assert _run(bootstrap) == 0
    assert {path.split("?")[0] for _, path in fake.calls} == {"/evaluation-sets"}
    assert _outputs(env)["quality_gate_id"] == "gate-from-secret"
    assert _outputs(env)["evaluation_set_id"] == set_id

    # Both set: no request at all.
    monkeypatch.setenv("ACCURACY_EVAL_SET_ID", "set-from-secret")
    fake.calls.clear()
    assert _run(bootstrap) == 0
    assert fake.calls == []


@pytest.mark.parametrize(
    ("run_id", "safety_run_id"),
    [("33333333-3333-3333-3333-333333333333", ""), ("", "44444444-4444-4444-4444-444444444444")],
)
def test_resolve_only_needs_no_set_for_an_explicit_run(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_id: str,
    safety_run_id: str,
) -> None:
    gate_id = fake.add_gate(GATE_NAME)
    monkeypatch.setenv("EVALUATION_RUN_ID", run_id)
    monkeypatch.setenv("SAFETY_EVAL_RUN_ID", safety_run_id)
    assert _run(bootstrap, "--resolve-only") == 0
    assert {path.split("?")[0] for _, path in fake.calls} == {"/quality-gates"}
    assert _outputs(env) == {"resolved": "true", "changed": "false", "quality_gate_id": gate_id}

    monkeypatch.setenv("EVALUATION_RUN_ID", "LATEST")
    assert _run(bootstrap, "--resolve-only") == 1


def test_resolve_only_missing_fails_or_warns(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake.add_set(SET_NAME)
    assert _run(bootstrap, "--resolve-only") == 1
    assert "No managed quality gate found by name" in capsys.readouterr().err

    monkeypatch.setenv("EVAL_BOOTSTRAP_ALLOW_MISSING", "true")
    assert _run(bootstrap, "--resolve-only") == 0
    assert "::warning::" in capsys.readouterr().out
    assert _outputs(env)["resolved"] == "false"
    assert "quality_gate_id" not in _outputs(env)
    assert fake.writes == []


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def test_required_inputs(
    bootstrap: ModuleType,
    fake: FakeRudix,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("RUDIX_API_TOKEN", "not a token")
    assert _run(bootstrap) == 1
    assert "RUDIX_API_TOKEN is not a Rudix API token" in capsys.readouterr().err
    monkeypatch.setenv("RUDIX_API_TOKEN", "")
    assert _run(bootstrap) == 1
    assert "RUDIX_API_TOKEN is not set" in capsys.readouterr().err
    monkeypatch.setenv("RUDIX_API_BASE_URL", "")
    assert _run(bootstrap) == 1
    assert "RUDIX_API_BASE_URL is not set" in capsys.readouterr().err
    monkeypatch.setenv("RUDIX_API_BASE_URL", API)
    monkeypatch.setenv("RUDIX_API_TOKEN", "'eyJ.a.b'")
    monkeypatch.setenv("EVAL_INGEST_TIMEOUT_SEC", "soon")
    assert _run(bootstrap) == 1
    assert "EVAL_INGEST_TIMEOUT_SEC must be an integer" in capsys.readouterr().err
    assert fake.writes == []


def test_connection_errors_are_reported(
    bootstrap: ModuleType,
    env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unreachable(*_: Any, **__: Any) -> Any:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", unreachable)
    assert _run(bootstrap, "--resolve-only") == 1
    err = capsys.readouterr().err
    assert "API connection error: GET /evaluation-sets" in err
    _assert_safe(err)


def test_error_details_are_short_strings_only(bootstrap: ModuleType) -> None:
    api_module = sys.modules["eval_api"]
    assert api_module._safe_detail(b"not json") == ""
    assert api_module._safe_detail(json.dumps({"detail": [{"msg": "x"}]}).encode()) == ""
    assert len(api_module._safe_detail(json.dumps({"detail": "x" * 999}).encode())) == 200
