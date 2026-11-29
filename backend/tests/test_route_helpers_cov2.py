"""Coverage round 2 for route helpers (OpenAPI surface iteration, rate-limit path template)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.api import openapi_surface
from app.rate_limit import dependencies as rl_dependencies


def test_iter_routes_skips_routes_without_a_string_path(monkeypatch: pytest.MonkeyPatch) -> None:
    contexts = [
        SimpleNamespace(path=None, methods={"GET"}),
        SimpleNamespace(path="/v1/ok", methods={"POST", "GET"}, tags=["docs"], deprecated=True),
        SimpleNamespace(path="/v1/ws", methods=None),
    ]
    monkeypatch.setattr("fastapi.routing.iter_route_contexts", lambda routes: iter(contexts))
    infos = list(openapi_surface.iter_routes([object()]))
    assert [(i.method, i.path) for i in infos] == [
        ("GET", "/v1/ok"),
        ("POST", "/v1/ok"),
        (openapi_surface.WEBSOCKET_METHOD, "/v1/ws"),
    ]
    assert infos[0].tags == ("docs",)
    assert infos[0].deprecated is True
    assert infos[2].tags == ()


def test_route_path_template_prefers_matched_route_path() -> None:
    def request(**scope: object) -> Request:
        return Request({"type": "http", "headers": [], "path": "/v1/items/42", **scope})

    templated = request(route=SimpleNamespace(path="/v1/items/{item_id}"))
    assert rl_dependencies._route_path_template(templated) == "/v1/items/{item_id}"
    assert rl_dependencies._route_path_template(request()) == "/v1/items/42"
    assert rl_dependencies._route_path_template(request(route=SimpleNamespace(path=""))) == (
        "/v1/items/42"
    )
    assert rl_dependencies._route_path_template(request(route=SimpleNamespace(path=5))) == (
        "/v1/items/42"
    )
