"""1.0.0 shared anchors and the general-availability snapshot section (S1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from tests.test_settings_split import SNAPSHOT_ENV

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


def test_snapshot_has_the_general_availability_section(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in SNAPSHOT_ENV.items():
        monkeypatch.setenv(key, value)
    snapshot = Settings(_env_file=None).sanitized_snapshot()  # type: ignore[call-arg]
    # Later tasks add booleans and sanitized values after their anchors.
    assert isinstance(snapshot["general_availability"], dict)
    source = (BACKEND_DIR / "app/core/settings/snapshot.py").read_text()
    for task in ("B1", "D2"):
        assert source.count(f"# anchor: v100-{task}\n") == 1


def test_shared_anchors_exist() -> None:
    settings_dir = BACKEND_DIR / "app/core/settings"
    account = (settings_dir / "account_security.py").read_text()
    billing = (settings_dir / "billing.py").read_text()
    assert account.count("# v100-B1\n") == 1
    assert account.count("# v100-B2\n") == 1
    assert billing.count("# v100-B1\n") == 1
    celery = (BACKEND_DIR / "app/workers/celery_app.py").read_text()
    for task in ("B1", "D2"):
        assert celery.count(f"# anchor: v100-{task}\n") == 3
    env_example = (REPO_DIR / ".env.example").read_text()
    assert env_example.count("# --- General availability (1.0.0) ---\n") == 1
    for task in ("A1", "B1", "B2", "D2"):
        assert env_example.count(f"# anchor: v100-{task}\n") == 1
