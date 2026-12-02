"""deploy/scripts/known_hosts_key.sh: pinned host key for Terraform from known_hosts content."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "scripts" / "known_hosts_key.sh"
BASH = shutil.which("bash")
ED25519 = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
ECDSA = "AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgw="

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


def _run(content: str) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    return subprocess.run(
        [BASH, str(SCRIPT)], input=content, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (f"203.0.113.10 ssh-ed25519 {ED25519}\n", f"ssh-ed25519 {ED25519}"),
        (f"[203.0.113.10]:2222 ssh-ed25519 {ED25519}", f"ssh-ed25519 {ED25519}"),
        (f"ssh-ed25519 {ED25519}", f"ssh-ed25519 {ED25519}"),
        (
            f"# 203.0.113.10:22 SSH-2.0-OpenSSH_9.6\n\n"
            f"203.0.113.10 ecdsa-sha2-nistp256 {ECDSA}\n"
            f"203.0.113.10 ssh-ed25519 {ED25519}\n",
            f"ecdsa-sha2-nistp256 {ECDSA}",
        ),
        (f"203.0.113.10 ssh-ed25519 {ED25519}\r\n", f"ssh-ed25519 {ED25519}"),
        (f"@cert-authority *.example ssh-ed25519 {ED25519} ca", f"ssh-ed25519 {ED25519}"),
    ],
)
def test_extracts_the_first_host_key(content: str, expected: str) -> None:
    result = _run(content)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


@pytest.mark.parametrize(
    ("content", "shape"),
    [
        ("", "0 key line(s) with field counts [], 1 comment/blank line(s)"),
        ("staging.example.test", "1 key line(s) with field counts [1], 0 comment/blank line(s)"),
        (
            "SHA256:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG",
            "1 key line(s) with field counts [1]",
        ),
        (f"203.0.113.10 {ED25519}", "1 key line(s) with field counts [2]"),
        ("# only a comment", "0 key line(s) with field counts [], 1 comment/blank line(s)"),
    ],
)
def test_explains_unusable_content_without_printing_it(content: str, shape: str) -> None:
    result = _run(content)
    assert result.returncode == 1
    assert result.stdout == ""
    assert shape in result.stderr
    assert "ssh-keyscan" in result.stderr
    for token in content.split():
        if len(token) > 12:
            assert token not in result.stderr
