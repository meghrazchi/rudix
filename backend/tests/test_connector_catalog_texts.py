"""Every connector has a sentence of its own in the catalog of the app, in every language."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.domains.connectors.services.provider_registry import default_provider_registry

_SOURCE = Path(__file__).parents[2] / "frontend" / "src"
_CATALOG = _SOURCE / "components" / "connectors" / "ProviderCatalog.tsx"


def _described() -> dict[str, str]:
    """Provider key -> message key, from the table in the component."""
    table = re.search(r"DESCRIPTION_KEYS[^{]*\{(.*?)\n\};", _CATALOG.read_text("utf-8"), re.DOTALL)
    assert table is not None, "the table was moved; look for it at its new place"
    return dict(re.findall(r'"?([\w-]+)"?:\s*"(\w+)"', table[1]))


def test_every_registered_provider_is_described() -> None:
    registered = {provider.key for provider in default_provider_registry.list()}
    assert registered and registered - set(_described()) == set()


@pytest.mark.parametrize("language", ["en", "de", "es", "fr", "ar", "fa"])
def test_the_descriptions_exist_in_every_language(language: str) -> None:
    messages = json.loads((_SOURCE / "i18n" / "messages" / f"{language}.json").read_text("utf-8"))
    texts = messages["connectors"]["page"]["catalog"]
    assert [key for key in _described().values() if not texts.get(key, "").strip()] == []
