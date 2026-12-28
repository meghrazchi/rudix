"""The setup guides in the interface name the scopes that the sign-in asks for."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.domains.connectors.services.provider_registry import default_provider_registry

_SETUP = Path(__file__).parents[2] / "frontend/src/components/connectors/setup"
_ENTRY = re.compile(r'scope:\s*"([^"]+)",\s*required:\s*(true|false)')
_GUIDES = {
    "CONFLUENCE_SCOPES": "confluence",
    "GOOGLE_DRIVE_SCOPES": "google_drive",
    "MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES": "microsoft-sharepoint-onedrive",
}


def _guides() -> dict[str, dict[str, bool]]:
    if not _SETUP.is_dir():
        pytest.skip("the frontend is not part of this checkout")
    parts = re.split(
        r"export const (\w+): OAuthScope\[\] =", (_SETUP / "oauthScopes.ts").read_text()
    )
    return {
        name: {scope: needed == "true" for scope, needed in _ENTRY.findall(body)}
        for name, body in zip(parts[1::2], parts[2::2], strict=True)
    }


def test_every_guide_is_compared() -> None:
    assert set(_guides()) == set(_GUIDES)


@pytest.mark.parametrize("name", _GUIDES)
def test_a_guide_names_every_scope_the_sign_in_asks_for(name: str) -> None:
    oauth = default_provider_registry.require(_GUIDES[name]).oauth
    assert oauth is not None
    listed = _guides()[name]
    assert set(oauth.default_scopes) <= set(listed)
    assert all(listed[scope] for scope in oauth.required_scopes)


@pytest.mark.parametrize("name", _GUIDES)
def test_a_guide_names_no_other_scope(name: str) -> None:
    oauth = default_provider_registry.require(_GUIDES[name]).oauth
    assert oauth is not None
    known = {*oauth.default_scopes, *oauth.required_scopes, *oauth.optional_scopes}
    listed = _guides()[name]
    assert set(listed) <= known
    # Needed, but not among the granted scopes that a provider names after the sign-in.
    needed = {scope for scope, needed in listed.items() if needed} - {"offline_access"}
    assert needed == set(oauth.required_scopes)
