"""R10-02: removed settings that are still set are reported by name, never by value."""

from __future__ import annotations

from pathlib import Path

from app.core.config import ENV_FILES
from app.core.settings.removed import REMOVED_SETTINGS, present_removed_settings


def test_removed_settings_catalogue() -> None:
    assert set(REMOVED_SETTINGS) == {"CHAT_WS_ALLOW_QUERY_TOKEN", "CHAT_PIPELINE_V2"}
    assert all(note.startswith("removed in 1.0.0: ") for note in REMOVED_SETTINGS.values())


def test_env_set_reports_each_name_once(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("chat_pipeline_v2=false\nCHAT_WS_ALLOW_QUERY_TOKEN=true\n")
    environ = {"CHAT_WS_ALLOW_QUERY_TOKEN": "true", "OTHER": "1"}
    assert present_removed_settings(environ, [str(env_file)]) == [
        "CHAT_WS_ALLOW_QUERY_TOKEN",
        "CHAT_PIPELINE_V2",
    ]


def test_environ_only_and_case_insensitive() -> None:
    assert present_removed_settings({"chat_pipeline_v2": "false"}, []) == ["CHAT_PIPELINE_V2"]


def test_unset_reports_nothing(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("CHAT_STREAM_MODE=live\n# CHAT_PIPELINE_V2=false\n")
    missing = tmp_path / "missing.env"
    assert present_removed_settings({"PATH": "/bin"}, [str(env_file), str(missing)]) == []


def test_unreadable_env_file_is_skipped(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"CHAT_PIPELINE_V2=\xff\xfe\n")
    assert present_removed_settings({}, [str(env_file)]) == []


def test_settings_reads_the_same_env_files() -> None:
    from app.core.config import Settings

    assert tuple(Settings.model_config["env_file"]) == ENV_FILES  # type: ignore[arg-type]
