#!/usr/bin/env python3
"""CI evaluation bootstrap: keep the managed evaluation set and quality gate in step.

Runs before ``accuracy_eval_runner.py`` in ``.github/workflows/accuracy-eval.yml``. It is
idempotent: a second run with an unchanged ``ci/eval/`` makes no writes and does not publish.

Sync mode (default):
  1. Documents: for every document of the datasets, reuse an indexed document with the same
     filename and content hash tag (``ci-eval-sha256:<hash>``), else upload it, then wait
     until it is indexed (fails on failed ingestion or after EVAL_INGEST_TIMEOUT_SEC). Older
     CI-tagged versions of a changed document are then deleted (needs the documents token;
     a refusal is a warning naming the IDs).
  2. Evaluation set: found by name in the token's organisation, created when missing.
  3. Questions: the questions the repository owns carry ``metadata.ci_key``. Missing ones are
     created, changed ones updated (re-created when a field must be cleared), and owned ones
     no longer in the repository deleted. Questions without ``ci_key`` (added in the UI) are
     never touched.
  4. Publish: only when questions changed or the set was created or is a draft (a description
     change is written in place without a new version).
  5. Quality gate: found by name, created with the manifest thresholds when missing; an
     existing gate is never changed.

Resolve mode (``--resolve-only`` or EVAL_BOOTSTRAP_MODE=resolve): no writes; finds the set
and the gate by name (or checks the override IDs) for the quality-gate workflow.

The resolved IDs go to $GITHUB_OUTPUT (``evaluation_set_id``, ``quality_gate_id``,
``resolved``, ``changed``) and $GITHUB_ENV (ACCURACY_EVAL_SET_ID, QUALITY_GATE_ID).

Required environment variables:
  RUDIX_API_BASE_URL         Base URL of the Rudix API, e.g. https://staging.example.com/api/v1
  RUDIX_API_TOKEN            Token with scopes evaluations:manage (sets, questions, gates) and
                             documents:read (find the uploaded documents)

Optional:
  RUDIX_DOCUMENTS_API_TOKEN  Token for the document calls (list, upload, status, delete of
                             superseded versions). Uploads and deletes need documents:write
                             on a credential that acts for a user (an API key created by an
                             owner or admin); a service-account token cannot upload or delete.
                             Defaults to RUDIX_API_TOKEN.
  ACCURACY_EVAL_SET_ID       Use this existing set as is: no request for it, no documents or
                             questions synced
  QUALITY_GATE_ID            Use this existing gate as is (no request for it). With both IDs set
                             the script makes no request, so a token with only evaluations:run
                             and quality_gates:run keeps working.
  ACCURACY_EVAL_SET_NAME     Name of the managed set (default: the manifest's)
  QUALITY_GATE_NAME          Name of the managed gate (default: the manifest's)
  EVAL_DATASET_DIR           Dataset root (default: ci/eval next to this script)
  EVAL_BOOTSTRAP_MODE        'sync' (default) or 'resolve'
  EVALUATION_RUN_ID, SAFETY_EVAL_RUN_ID  Resolve mode: the set is looked up only for
                             EVALUATION_RUN_ID=latest (or when neither is set)
  EVAL_BOOTSTRAP_ALLOW_MISSING  Resolve mode: 'true' turns a missing set or gate into a
                             warning with resolved=false (exit 0)
  EVAL_INGEST_TIMEOUT_SEC    Max seconds to wait for document indexing (default: 900)
  EVAL_INGEST_POLL_INTERVAL_SEC  Seconds between document status polls (default: 10)

Never prints tokens or document text.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from eval_api import (
    Api,
    ApiError,
    BootstrapError,
    _append,
    _env,
    _env_bool,
    _env_int,
    _fail,
    _info,
    _token,
    _warn,
)
from eval_dataset import (
    DatasetError,
    DatasetQuestion,
    Manifest,
    load_datasets,
    load_manifest,
)
from eval_documents import ensure_documents

DEFAULT_DATASET_DIR = Path(__file__).resolve().parents[1] / "eval"
MANAGED_TAG = "ci-managed"
CI_KEY = "ci_key"
CI_SOURCE = "ci_source"
# Fields a PATCH cannot clear: a change to null re-creates the question.
UNCLEARABLE_FIELDS = (
    "expected_answer",
    "expected_page_number",
    "difficulty",
    "question_language",
    "expected_answer_language",
)
COMPARED_FIELDS = (
    "question",
    "expected_answer",
    "expected_document_id",
    "expected_page_number",
    "difficulty",
    "question_language",
    "expected_answer_language",
)


# ---------------------------------------------------------------------------
# Evaluation set and questions
# ---------------------------------------------------------------------------


def _by_name(items: list[dict[str, Any]], name: str, kind: str, id_var: str) -> dict | None:
    matches = [item for item in items if item.get("name") == name]
    if len(matches) > 1:
        raise BootstrapError(
            f"{len(matches)} {kind}s are named {name!r}; rename the extra ones or set {id_var}."
        )
    return matches[0] if matches else None


def find_set(api: Api, *, name: str) -> dict[str, Any] | None:
    try:
        sets = api.pages("/evaluation-sets")
    except ApiError as exc:
        raise _fail("Listing evaluation sets", exc) from None
    return _by_name(sets, name, "evaluation set", "ACCURACY_EVAL_SET_ID")


def ensure_set(api: Api, manifest: Manifest, name: str) -> tuple[dict[str, Any], bool]:
    """The managed set and whether it was created.

    A changed manifest description is written in place; it does not count as a change, so it
    does not publish a new version on its own.
    """
    found = find_set(api, name=name)
    try:
        if found is None:
            body: dict[str, Any] = {"name": name}
            if manifest.set_description:
                body["description"] = manifest.set_description
            created = api.call("POST", "/evaluation-sets", body=body)
            _info(f"Evaluation set created: {created['evaluation_set_id']}")
            return created, True
        if manifest.set_description and found.get("description") != manifest.set_description:
            api.call(
                "PATCH",
                f"/evaluation-sets/{found['evaluation_set_id']}",
                body={"description": manifest.set_description},
            )
    except ApiError as exc:
        raise _fail("Creating or updating the evaluation set", exc) from None
    return found, False


def desired_question(question: DatasetQuestion, document_ids: dict[str, str]) -> dict[str, Any]:
    tags = list(dict.fromkeys([*question.tags, MANAGED_TAG]))
    return {
        "question": question.question,
        "expected_answer": question.expected_answer,
        "expected_document_id": document_ids[question.document] if question.document else None,
        "expected_page_number": question.expected_page_number,
        "difficulty": question.difficulty,
        "question_language": question.question_language,
        "expected_answer_language": question.expected_answer_language,
        "tags": tags,
        "metadata": {CI_KEY: question.key, CI_SOURCE: question.source},
    }


def _changes(existing: dict[str, Any], desired: dict[str, Any]) -> dict[str, Any] | None:
    """The PATCH body that turns ``existing`` into ``desired``; ``None`` means re-create."""
    patch: dict[str, Any] = {}
    for name in COMPARED_FIELDS:
        if existing.get(name) == desired[name]:
            continue
        if desired[name] is None and name in UNCLEARABLE_FIELDS:
            return None
        patch[name] = "" if desired[name] is None else desired[name]
    if list(existing.get("tags") or []) != desired["tags"]:
        patch["tags"] = desired["tags"]
    metadata = existing.get("metadata") or {}
    if any(metadata.get(key) != value for key, value in desired["metadata"].items()):
        patch["metadata"] = desired["metadata"]
    return patch


def _create_body(desired: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in desired.items() if value is not None}


@dataclass
class QuestionCounts:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    kept: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated or self.deleted)


def sync_questions(
    api: Api,
    set_id: str,
    questions: tuple[DatasetQuestion, ...],
    document_ids: dict[str, str],
) -> QuestionCounts:
    path = f"/evaluation-sets/{set_id}/questions"
    counts = QuestionCounts()
    try:
        existing_items = api.pages(path)
        owned: dict[str, dict[str, Any]] = {}
        for item in existing_items:
            key = (item.get("metadata") or {}).get(CI_KEY)
            if not isinstance(key, str):
                counts.kept += 1
            elif key in owned:
                # A copy of an owned question (for example duplicated by hand): one stays.
                api.call("DELETE", f"{path}/{item['evaluation_question_id']}")
                counts.deleted += 1
            else:
                owned[key] = item

        for question in questions:
            desired = desired_question(question, document_ids)
            current = owned.pop(question.key, None)
            if current is None:
                api.call("POST", path, body=_create_body(desired))
                counts.created += 1
                continue
            patch = _changes(current, desired)
            question_path = f"{path}/{current['evaluation_question_id']}"
            if patch is None:
                api.call("DELETE", question_path)
                api.call("POST", path, body=_create_body(desired))
                counts.updated += 1
            elif patch:
                api.call("PATCH", question_path, body=patch)
                counts.updated += 1
            else:
                counts.unchanged += 1

        # Owned questions that are no longer in the repository.
        for item in owned.values():
            api.call("DELETE", f"{path}/{item['evaluation_question_id']}")
            counts.deleted += 1
    except ApiError as exc:
        raise _fail("Syncing the evaluation questions", exc) from None
    return counts


def publish(api: Api, set_id: str) -> None:
    try:
        response = api.call("POST", f"/evaluation-sets/{set_id}/publish")
    except ApiError as exc:
        raise _fail("Publishing the evaluation set", exc) from None
    _info(f"Evaluation set published as version {response.get('version_number')}")


# ---------------------------------------------------------------------------
# Quality gate
# ---------------------------------------------------------------------------


def find_gate(api: Api, *, name: str) -> dict[str, Any] | None:
    try:
        gates = api.pages("/quality-gates")
    except ApiError as exc:
        raise _fail("Listing quality gates", exc) from None
    return _by_name(gates, name, "quality gate", "QUALITY_GATE_ID")


def ensure_gate(api: Api, manifest: Manifest, name: str) -> dict[str, Any]:
    found = find_gate(api, name=name)
    if found is not None:
        return found
    body: dict[str, Any] = {"name": name, "thresholds": manifest.gate_thresholds}
    if manifest.gate_description:
        body["description"] = manifest.gate_description
    try:
        created: dict[str, Any] = api.call("POST", "/quality-gates", body=body)
    except ApiError as exc:
        raise _fail("Creating the quality gate", exc) from None
    _info(f"Quality gate created: {created['quality_gate_id']}")
    return created


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


@dataclass
class Result:
    evaluation_set_id: str | None
    quality_gate_id: str | None
    changed: bool = False
    resolved: bool = True


def _emit(result: Result) -> None:
    outputs = {
        "resolved": "true" if result.resolved else "false",
        "changed": str(result.changed).lower(),
    }
    env: dict[str, str] = {}
    if result.evaluation_set_id:
        outputs["evaluation_set_id"] = result.evaluation_set_id
        env["ACCURACY_EVAL_SET_ID"] = result.evaluation_set_id
    if result.quality_gate_id:
        outputs["quality_gate_id"] = result.quality_gate_id
        env["QUALITY_GATE_ID"] = result.quality_gate_id
    _append("GITHUB_OUTPUT", outputs)
    _append("GITHUB_ENV", env)
    _info(f"Evaluation set: {result.evaluation_set_id or '(not found)'}")
    _info(f"Quality gate:   {result.quality_gate_id or '(not found)'}")


def _set_needed_for_gate() -> bool:
    """Resolve mode: the gate reads the set only for ``EVALUATION_RUN_ID=latest``.

    An explicit run ID, or a safety run alone, needs only the gate.
    """
    run_id = _env("EVALUATION_RUN_ID").lower()
    if run_id:
        return run_id == "latest"
    return not _env("SAFETY_EVAL_RUN_ID")


def resolve(api: Api, load: Callable[[], Manifest]) -> Result:
    """Find the IDs without writes. A set ID or gate ID given in the environment is used as
    is, without a lookup, so a token without ``evaluations:manage`` works with both set."""
    set_id = _env("ACCURACY_EVAL_SET_ID") or None
    gate_id = _env("QUALITY_GATE_ID") or None
    set_needed = _set_needed_for_gate()
    if not gate_id or (set_needed and not set_id):
        manifest = load()
        if set_needed and not set_id:
            name = _env("ACCURACY_EVAL_SET_NAME") or manifest.set_name
            found_set = find_set(api, name=name)
            set_id = found_set["evaluation_set_id"] if found_set else None
        if not gate_id:
            name = _env("QUALITY_GATE_NAME") or manifest.gate_name
            found_gate = find_gate(api, name=name)
            gate_id = found_gate["quality_gate_id"] if found_gate else None
    missing = [
        label
        for label, value, needed in (
            ("evaluation set", set_id, set_needed),
            ("quality gate", gate_id, True),
        )
        if needed and not value
    ]
    result = Result(evaluation_set_id=set_id, quality_gate_id=gate_id, resolved=not missing)
    if missing:
        message = (
            f"No managed {' or '.join(missing)} found by name. Run the Accuracy Evaluation "
            "workflow once (it bootstraps them), or set the ID secrets."
        )
        if not _env_bool("EVAL_BOOTSTRAP_ALLOW_MISSING"):
            raise BootstrapError(message)
        _warn(message)
    return result


def sync(api: Api, docs_api: Api, root: Path) -> Result:
    """Sync the managed set and gate. A set ID or gate ID given in the environment is used
    as is, with no request at all, so the nightly keeps working with only the
    ``evaluations:run`` and ``quality_gates:run`` scopes when both are set."""
    set_id = _env("ACCURACY_EVAL_SET_ID")
    gate_id = _env("QUALITY_GATE_ID")
    changed = False
    manifest = load_manifest(root) if not (set_id and gate_id) else None
    if set_id:
        _info("ACCURACY_EVAL_SET_ID is set: using that set as is (no documents or questions).")
    else:
        assert manifest is not None
        dataset = load_datasets(root)
        _info(f"Dataset: {len(dataset.documents)} documents, {len(dataset.questions)} questions")
        # Documents first: a failed upload or ingestion leaves no half-made set behind.
        document_ids = ensure_documents(
            docs_api,
            dataset.documents,
            _env_int("EVAL_INGEST_TIMEOUT_SEC", 900),
            _env_int("EVAL_INGEST_POLL_INTERVAL_SEC", 10),
        )
        name = _env("ACCURACY_EVAL_SET_NAME") or manifest.set_name
        evaluation_set, changed = ensure_set(api, manifest, name)
        set_id = evaluation_set["evaluation_set_id"]
        counts = sync_questions(api, set_id, dataset.questions, document_ids)
        _info(
            f"Questions: {counts.created} created, {counts.updated} updated, "
            f"{counts.deleted} deleted, {counts.unchanged} unchanged, "
            f"{counts.kept} added in the UI kept"
        )
        changed = changed or counts.changed
        if changed or evaluation_set.get("status") != "published":
            publish(api, set_id)
            changed = True
        else:
            _info("Nothing changed: the set is not published again.")
    if gate_id:
        _info("QUALITY_GATE_ID is set: using that gate as is.")
    else:
        assert manifest is not None
        gate = ensure_gate(api, manifest, _env("QUALITY_GATE_NAME") or manifest.gate_name)
        gate_id = gate["quality_gate_id"]
    return Result(evaluation_set_id=set_id, quality_gate_id=gate_id, changed=changed)


def run(argv: list[str]) -> int:
    resolve_only = "--resolve-only" in argv or _env("EVAL_BOOTSTRAP_MODE").lower() == "resolve"
    base = _env("RUDIX_API_BASE_URL").rstrip("/")
    if not base:
        raise BootstrapError("Required environment variable RUDIX_API_BASE_URL is not set.")
    if not _env("RUDIX_API_TOKEN"):
        raise BootstrapError("Required environment variable RUDIX_API_TOKEN is not set.")
    api = Api(base, _token("RUDIX_API_TOKEN"))
    root = Path(_env("EVAL_DATASET_DIR") or DEFAULT_DATASET_DIR)
    if resolve_only:
        _info("Resolve-only mode: no writes.")
        result = resolve(api, lambda: load_manifest(root))
    else:
        docs_api = (
            Api(base, _token("RUDIX_DOCUMENTS_API_TOKEN"))
            if _env("RUDIX_DOCUMENTS_API_TOKEN")
            else api
        )
        result = sync(api, docs_api, root)
    _emit(result)
    return 0


def main() -> None:
    try:
        code = run(sys.argv[1:])
    except (BootstrapError, DatasetError) as exc:
        print(f"[eval-bootstrap] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
    sys.exit(code)


if __name__ == "__main__":
    main()
