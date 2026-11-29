"""The graph services package exposes GraphService lazily and rejects unknown names."""

from __future__ import annotations

import pytest

import app.domains.graph.services as graph_services
from app.domains.graph.services.graph_service import GraphService


def test_graph_service_is_resolved_lazily() -> None:
    assert graph_services.GraphService is GraphService
    assert graph_services.__all__ == ["GraphService"]


def test_unknown_attribute_raises_attribute_error() -> None:
    with pytest.raises(AttributeError, match="has no attribute 'Missing'"):
        _ = graph_services.Missing  # type: ignore[attr-defined]
