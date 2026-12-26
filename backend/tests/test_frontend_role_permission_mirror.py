"""The frontend's ROLE_PERMISSIONS mirror matches the backend map role by role.

The frontend gates pages synchronously on its own copy of the map
(``frontend/src/lib/role-permissions.ts``). A permission added only on the backend hides
the page from every role that holds it: the service-accounts page showed "You need the
service_accounts:list permission" to owners because the mirror lacked those keys.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.models.permissions import ROLE_PERMISSIONS

REPO_ROOT = Path(__file__).resolve().parents[2]
MIRROR = REPO_ROOT / "frontend" / "src" / "lib" / "role-permissions.ts"

_MAP_START = "export const ROLE_PERMISSIONS"
_ROLE_RE = re.compile(r"(\w+): new Set\(\[(.*?)\]\)", re.S)
_KEY_RE = re.compile(r'"([^"]+)"')


def _frontend_map() -> dict[str, set[str]]:
    source = MIRROR.read_text(encoding="utf-8")
    start = source.index(_MAP_START)
    body = source[start : source.index("\n};", start)]
    return {
        match.group(1): set(_KEY_RE.findall(match.group(2))) for match in _ROLE_RE.finditer(body)
    }


def _backend_map() -> dict[str, set[str]]:
    return {role: {str(p) for p in perms} for role, perms in ROLE_PERMISSIONS.items()}


@pytest.mark.skipif(not MIRROR.is_file(), reason="frontend tree not checked out")
def test_frontend_mirror_has_the_same_roles() -> None:
    assert set(_frontend_map()) == set(_backend_map())


@pytest.mark.skipif(not MIRROR.is_file(), reason="frontend tree not checked out")
@pytest.mark.parametrize("role", sorted(ROLE_PERMISSIONS))
def test_frontend_mirror_matches_backend_permissions(role: str) -> None:
    frontend = _frontend_map().get(role, set())
    backend = _backend_map()[role]
    assert sorted(backend - frontend) == [], f"{role}: missing in frontend mirror"
    assert sorted(frontend - backend) == [], f"{role}: not granted by the backend"


@pytest.mark.skipif(not MIRROR.is_file(), reason="frontend tree not checked out")
@pytest.mark.parametrize("role", ["owner", "admin", "developer"])
def test_service_account_admins_see_the_page(role: str) -> None:
    assert "service_accounts:list" in _frontend_map()[role]
    assert "service_accounts:create" in _frontend_map()[role]
