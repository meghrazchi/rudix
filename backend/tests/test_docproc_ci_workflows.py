"""CI, image scan, and release wiring of the Rust docproc service (1.5.0, R15-02)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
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


def test_ci_job_audits_the_fuzz_lockfile_r15_07() -> None:
    runs = _runs(_workflow("ci.yml")["jobs"]["docproc"])
    assert (
        "cargo deny --manifest-path fuzz/Cargo.toml --locked --config deny.toml check"
        " advisories bans sources"
    ) in runs
    assert "cargo audit --deny warnings --file fuzz/Cargo.lock" in runs
    assert (_SERVICE / "fuzz" / "Cargo.lock").is_file()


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


def test_leptonica_bindgen_does_not_need_c11_atomics() -> None:
    # bindgen fails on "unknown type name 'atomic_int'" in leptonica/environ.h when two clang
    # resource dirs are on its include path; every leptonica build declares no C11 atomics.
    flag = "-D__STDC_NO_ATOMICS__"
    assert _workflow("ci.yml")["jobs"]["docproc"]["env"]["BINDGEN_EXTRA_CLANG_ARGS"] == flag
    fuzz_env = _workflow("docproc-fuzz.yml")["jobs"]["fuzz"]["env"]
    assert fuzz_env["BINDGEN_EXTRA_CLANG_ARGS"] == flag
    dockerfile = (_SERVICE / "Dockerfile").read_text()
    builder = dockerfile.split(" AS pdfium", 1)[0]
    assert f"BINDGEN_EXTRA_CLANG_ARGS={flag}" in builder


def test_fuzz_workflow_runs_every_target_bounded_and_nightly_r15_07() -> None:
    workflow = _workflow("docproc-fuzz.yml")
    triggers = workflow[True]
    assert "pull_request" in triggers
    assert triggers["schedule"][0]["cron"]
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["fuzz"]
    targets = job["strategy"]["matrix"]["target"]
    assert targets == ["token", "request", "text", "pdf_geometry", "pdf"]
    for target in targets:
        assert (_SERVICE / "fuzz" / "fuzz_targets" / f"{target}.rs").is_file(), target
    runs = _runs(job)
    assert "rustup toolchain install nightly --profile minimal" in runs
    # The prebuilt cargo-fuzz is a musl binary and defaults to its own triple; ASan needs the
    # glibc target, and the sanitizer stays explicit so it can't silently drop to none.
    assert (
        "cargo +nightly fuzz run --target x86_64-unknown-linux-gnu --sanitizer address \\\n"
        '  "$TARGET" "fuzz/corpus/$TARGET"'
    ) in runs
    assert "--sanitizer=none" not in runs and "--sanitizer none" not in runs
    # The fuzz lockfile is checked before the fuzz build can rewrite it.
    assert "cargo +nightly fetch --locked --manifest-path fuzz/Cargo.toml" in runs
    assert runs.index("fetch --locked") < runs.index("fuzz run")
    assert "schedule) seconds=1800" in runs
    assert "*) seconds=60" in runs
    assert "-rss_limit_mb=2048" in runs
    assert "--example write_seeds -- fuzz/corpus" in runs
    assert "--test pdfium_seeds" in runs
    assert "sha256sum -c -" in runs


def _fuzz_step_script() -> str:
    steps = _workflow("docproc-fuzz.yml")["jobs"]["fuzz"]["steps"]
    (step,) = [step for step in steps if step.get("name") == "Fuzz"]
    return str(step["run"])


def _run_fuzz_step(
    tmp_path: Path, target: str, findings: list[str], fails: bool, exit_status: int = 77
) -> tuple[int, str, list[str], str]:
    """Runs the Fuzz step with a fake ``cargo`` that records its arguments, leaves one
    artifact per name in ``findings`` (``timeout-1``, ``crash-1``), and exits 1 when
    ``fails`` (libFuzzer stopped on a finding, with ``exit_status``), else 0."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "cargo"
    touches = "".join(f'touch "fuzz/artifacts/$TARGET/{name}"\n' for name in findings)
    fake.write_text(
        "#!/usr/bin/env bash\n"
        'echo "$@" > args.txt\n'
        'mkdir -p "fuzz/artifacts/$TARGET"\n'
        f"{touches}"
        + (
            f'echo "Error: Fuzz target exited with exit status: {exit_status}" >&2\n'
            if fails
            else ""
        )
        + f"exit {1 if fails else 0}\n"
    )
    fake.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "EVENT": "pull_request",
        "TARGET": target,
    }
    bash = shutil.which("bash") or "/bin/bash"
    result = subprocess.run(
        [bash, "-eo", "pipefail", "-c", _fuzz_step_script()],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    artifacts = tmp_path / "fuzz" / "artifacts" / target
    left = sorted(p.name for p in artifacts.iterdir()) if artifacts.is_dir() else []
    args = (tmp_path / "args.txt").read_text()
    return result.returncode, result.stdout, left, args


_PDF_FORK = "-fork=1 -ignore_timeouts=1 -ignore_ooms=1 -ignore_crashes=0"


def test_fuzz_workflow_runs_pdf_in_fork_mode_and_drops_contained(tmp_path: Path) -> None:
    """The pdf target keeps fuzzing past PDFium timeouts and OOMs (contained by the worker
    deadline and memory limit); their inputs are deleted before upload and counted in one
    warning per kind."""
    findings = ["timeout-1", "timeout-2", "oom-1"]
    status, out, left, args = _run_fuzz_step(tmp_path, "pdf", findings, False)
    assert status == 0
    assert _PDF_FORK in args
    assert "-timeout=30" in args
    assert out.count("::warning::") == 2
    assert "::warning::fuzz target pdf: 1 PDFium oom input(s)" in out
    assert "::warning::fuzz target pdf: 2 PDFium timeout input(s)" in out
    assert left == []


@pytest.mark.parametrize(("finding", "exit_status"), [("timeout-1", 70), ("oom-1", 71)])
def test_fuzz_workflow_passes_when_the_last_job_ends_at_a_contained_input(
    tmp_path: Path, finding: str, exit_status: int
) -> None:
    status, out, left, _ = _run_fuzz_step(tmp_path, "pdf", [finding], True, exit_status)
    assert status == 0
    assert "no crash and no leak was found" in out
    assert left == []


@pytest.mark.parametrize(
    ("target", "findings", "exit_status"),
    [
        ("pdf", ["oom-1", "crash-1"], 71),
        ("pdf", ["oom-1", "leak-1"], 71),
        ("pdf", ["oom-1"], 77),
        ("pdf", [], 71),
        ("text", ["oom-1"], 71),
    ],
)
def test_fuzz_workflow_never_hides_another_failure(
    tmp_path: Path, target: str, findings: list[str], exit_status: int
) -> None:
    status, _, _, _ = _run_fuzz_step(tmp_path, target, findings, True, exit_status)
    assert status != 0


@pytest.mark.parametrize("finding", ["crash-1", "leak-1"])
def test_fuzz_workflow_still_fails_and_keeps_pdf_crashes(tmp_path: Path, finding: str) -> None:
    status, out, left, _ = _run_fuzz_step(tmp_path, "pdf", ["timeout-1", finding], True)
    assert status != 0
    # The crash input stays for the upload step; the timeout input never does.
    assert left == [finding]
    assert "1 PDFium timeout input(s)" in out


@pytest.mark.parametrize("target", ["token", "request", "text", "pdf_geometry"])
def test_fuzz_workflow_keeps_defaults_for_other_targets(tmp_path: Path, target: str) -> None:
    status, out, left, args = _run_fuzz_step(tmp_path, target, ["oom-1", "timeout-1"], True)
    assert status != 0
    assert "-fork" not in args and "-ignore_timeouts" not in args
    assert "::warning::" not in out
    assert left == ["oom-1", "timeout-1"]


def test_fuzz_workflow_passes_a_clean_run(tmp_path: Path) -> None:
    status, out, left, _ = _run_fuzz_step(tmp_path, "pdf", [], False)
    assert (status, left) == (0, [])
    assert "::warning::" not in out
    upload = [
        step
        for step in _workflow("docproc-fuzz.yml")["jobs"]["fuzz"]["steps"]
        if step.get("name") == "Upload crashing inputs"
    ]
    assert upload[0]["if"] == "failure()"
    assert upload[0]["with"]["path"] == "services/docproc/fuzz/artifacts/"


def test_fuzz_workflow_pins_the_image_pdfium_release_r15_07() -> None:
    env = _workflow("docproc-fuzz.yml")["jobs"]["fuzz"]["env"]
    dockerfile = (_SERVICE / "Dockerfile").read_text()
    assert f"ARG PDFIUM_RELEASE={env['PDFIUM_RELEASE']}" in dockerfile
    assert f"ARG PDFIUM_SHA256_AMD64={env['PDFIUM_SHA256_AMD64']}" in dockerfile


def test_fuzz_crate_is_outside_the_service_workspace_and_its_output_ignored_r15_07() -> None:
    workspace = (_SERVICE / "Cargo.toml").read_text()
    assert 'exclude = ["fuzz"]' in workspace
    assert '"crates/fuzzing"' in workspace
    fuzz = (_SERVICE / "fuzz" / "Cargo.toml").read_text()
    assert "cargo-fuzz = true" in fuzz
    assert 'libfuzzer-sys = "0.4"' in fuzz
    assert (_SERVICE / "fuzz" / "Cargo.lock").is_file()
    ignored = (_REPO / ".gitignore").read_text().splitlines()
    for path in ("target", "corpus", "artifacts"):
        assert f"services/docproc/fuzz/{path}/" in ignored, path


def test_audit_ignores_only_the_accepted_unmaintained_notice() -> None:
    """cargo audit ignores exactly RUSTSEC-2026-0543 (chrono, owner-accepted 2026-12-04)."""
    import tomllib

    config = tomllib.loads((_SERVICE / ".cargo" / "audit.toml").read_text())
    assert config["advisories"]["ignore"] == ["RUSTSEC-2026-0543"]
    deny = tomllib.loads((_SERVICE / "deny.toml").read_text())
    assert deny["advisories"]["ignore"] == []


def _run_kubeconform_step(tmp_path: Path, outputs: list[str]) -> tuple[int, int]:
    """Runs the manifest check with a fake ``docker``: call N prints ``outputs[N]`` and fails
    unless that is empty. Returns the exit status and the number of calls."""
    job = _workflow("ci.yml")["jobs"]["deploy-config"]
    (step,) = [s for s in job["steps"] if s.get("name") == "Validate rendered manifests"]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for number, text in enumerate(outputs, start=1):
        (tmp_path / f"out{number}").write_text(text)
    (bin_dir / "docker").write_text(
        "#!/usr/bin/env bash\n"
        f'cd "{tmp_path}"\n'
        "echo x >> calls\n"
        "n=$(($(wc -l < calls)))\n"
        'cat "out$n"\n'
        '[ ! -s "out$n" ]\n'
    )
    (bin_dir / "sleep").write_text("#!/usr/bin/env bash\n")
    for tool in ("docker", "sleep"):
        (bin_dir / tool).chmod(0o755)
    result = subprocess.run(
        [shutil.which("bash") or "/bin/bash", "-eo", "pipefail", "-c", str(step["run"])],
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "RUNNER_TEMP": str(tmp_path),
        },
        capture_output=True,
        check=False,
    )
    return result.returncode, len((tmp_path / "calls").read_text().splitlines())


_DOWNLOAD = "/m/a.yaml - Service a failed validation: failed downloading schema at https://x\n"
_INVALID = "/m/a.yaml - Service a failed validation: port must be an integer\n"


@pytest.mark.parametrize(
    ("outputs", "passes", "calls"),
    [
        ([""], True, 1),
        ([_DOWNLOAD, ""], True, 2),
        ([_DOWNLOAD] * 3, False, 3),
        ([_INVALID], False, 1),
        ([_DOWNLOAD + _INVALID], False, 1),
        (["docker: no such image\n"], False, 1),
    ],
)
def test_manifest_check_retries_only_failed_schema_downloads(
    tmp_path: Path, outputs: list[str], passes: bool, calls: int
) -> None:
    status, made = _run_kubeconform_step(tmp_path, outputs)
    assert (status == 0) is passes
    assert made == calls
