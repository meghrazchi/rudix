"""Settings removed in a release that operators may still have set (R10-02).

``Settings`` ignores unknown variables (``extra="ignore"``), so a removed setting that is
still in the environment or a dotenv file would be dropped silently. Startup logs one
``settings.removed_setting_present`` warning per name found, with the name and the note
only, never the value.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from dotenv import dotenv_values

REMOVED_SETTINGS: dict[str, str] = {
    "CHAT_WS_ALLOW_QUERY_TOKEN": "removed in 1.0.0: use ?ticket= or the Authorization header",
    "CHAT_PIPELINE_V2": "removed in 1.0.0: the staged pipeline always runs",
}


def _file_names(path: str) -> set[str]:
    if not Path(path).is_file():
        return set()
    try:
        return {name.upper() for name in dotenv_values(path)}
    except (OSError, UnicodeDecodeError):
        return set()


def present_removed_settings(environ: Mapping[str, str], env_files: Iterable[str]) -> list[str]:
    """Return the removed setting names present in ``environ`` or any of ``env_files``.

    Names match case-insensitively, as ``Settings`` reads them. The result follows the
    order of ``REMOVED_SETTINGS``, and each name appears once.
    """
    found = {name.upper() for name in environ}
    for path in env_files:
        found |= _file_names(path)
    return [name for name in REMOVED_SETTINGS if name in found]
