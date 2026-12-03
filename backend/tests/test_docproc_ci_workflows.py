"""CI, image scan, and release wiring of the Rust docproc service (1.5.0, R15-02)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_REPO = Path(__file__).resolve().parents[2]
_WORKFLOWS = _REPO / ".github" / "workflows"
_SERVICE = _REPO / "services" / "docproc"


def _workflow(name: str) -> dict[str, Any]:
    document = yaml.safe_load((_WORKFLOWS / name).read_text())
    assert isinstance(document, dict)
    return document


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_ci_job_formats_lints_tests_audits_and_builds() -> None:
    job = _workflow("ci.yml")["jobs"]["docproc"]
    assert job["defaults"]["run"]["working-directory"] == "services/docproc"
    runs = _runs(job)
    for command in (
        "rustup toolchain install",
        "cargo fmt --all --check",
        "cargo clippy --workspace --all-targets --locked -- -D warnings",
        "cargo test --workspace --locked",
        "cargo deny --locked check",
        "cargo audit --deny warnings",
        "cargo build --release --locked -p docproc-api",
    ):
        assert command in runs, command


def test_image_scan_builds_and_gates_the_docproc_image() -> None:
    workflow = _workflow("image-scan.yml")
    changes = _runs(workflow["jobs"]["changes"])
    assert "services/docproc/(Dockerfile|Cargo\\.lock" in changes
    job = workflow["jobs"]["image-scan"]
    runs = _runs(job)
    assert "-f services/docproc/Dockerfile services/docproc" in runs
    scans = [step for step in job["steps"] if step.get("name") == "Trivy scan docproc image"]
    assert scans and scans[0]["with"]["output"] == "artifacts/trivy-docproc.json"
    assert "--trivy artifacts/trivy-docproc.json" in runs


def test_release_builds_signs_and_scans_the_docproc_image() -> None:
    workflow = _workflow("release.yml")
    assert "services/**" in workflow[True]["push"]["paths"]
    build = workflow["jobs"]["build-images"]
    assert build["outputs"]["docproc_image"] == "${{ steps.image-refs.outputs.docproc_image }}"
    runs = _runs(build)
    assert "-f services/docproc/Dockerfile" in runs
    assert "--platform linux/amd64,linux/arm64" in runs
    assert "for name in api worker frontend-staging frontend-production docproc; do" in runs
    assert '"${DOCPROC_IMAGE}"; do' in runs
    assert "artifacts/image-digests/docproc.txt" in runs
    scan = workflow["jobs"]["scan-images"]
    assert "--trivy artifacts/trivy-docproc.json" in _runs(scan)


def test_service_layout_toolchain_and_build_output_ignored() -> None:
    for crate in ("api", "core", "storage", "telemetry"):
        assert (_SERVICE / "crates" / crate / "Cargo.toml").is_file(), crate
    for name in ("Cargo.lock", "deny.toml", "Dockerfile", "rust-toolchain.toml"):
        assert (_SERVICE / name).is_file(), name
    toolchain = (_SERVICE / "rust-toolchain.toml").read_text()
    assert 'channel = "1.96.0"' in toolchain
    dockerfile = (_SERVICE / "Dockerfile").read_text()
    assert "rust:1.96.0-slim-trixie@sha256:" in dockerfile
    assert "sha256sum -c -" in dockerfile
    assert "USER 10001" in dockerfile
    assert 'CMD ["/usr/local/bin/rudix-docproc", "healthcheck"]' in dockerfile
    assert "services/docproc/target/" in (_REPO / ".gitignore").read_text().splitlines()


def test_ocr_build_dependencies_and_traineddata_r15_04() -> None:
    job = _workflow("ci.yml")["jobs"]["docproc"]
    assert job["env"]["DOCPROC_REQUIRE_TESSERACT"] == "1"
    assert job["env"]["OMP_THREAD_LIMIT"] == "1"
    runs = _runs(job)
    for package in ("libclang-dev", "libtesseract-dev", "libleptonica-dev", "tesseract-ocr-eng"):
        assert package in runs, package
    assert (_SERVICE / "crates" / "ocr" / "Cargo.toml").is_file()
    dockerfile = (_SERVICE / "Dockerfile").read_text()
    worker = (_REPO / "backend" / "Dockerfile").read_text()
    for language in ("eng", "ara", "fas", "deu", "spa", "fra"):
        assert f"tesseract-ocr-{language}" in dockerfile, language
        assert f"tesseract-ocr-{language}" in worker, language
    for package in ("libtesseract-dev", "libleptonica-dev", "libclang-dev"):
        assert package in dockerfile, package
    assert "OMP_THREAD_LIMIT=1" in dockerfile
