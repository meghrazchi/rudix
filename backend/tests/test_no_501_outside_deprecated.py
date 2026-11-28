"""No route answers 501 unless it is deprecated (R09-07 exit criterion).

An AST scan of ``app/interfaces/http``: a route function (decorated with
``@<router>.get/post/put/patch/delete(...)``) that mentions ``HTTP_501_NOT_IMPLEMENTED`` or
``status_code=501`` must be marked deprecated, either with ``deprecated=True`` or with
``**<RouteDeprecation>.route_kwargs()`` from ``app/core/deprecation.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

HTTP_DIR = Path(__file__).resolve().parents[1] / "app" / "interfaces" / "http"
ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "api_route"}
AsyncOrSync = ast.FunctionDef | ast.AsyncFunctionDef


def _route_decorators(node: AsyncOrSync) -> list[ast.Call]:
    return [
        decorator
        for decorator in node.decorator_list
        if isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in ROUTE_METHODS
    ]


def _is_deprecated(decorator: ast.Call) -> bool:
    for keyword in decorator.keywords:
        if keyword.arg == "deprecated":
            return isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        if keyword.arg is None:
            value = keyword.value
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute)
                and value.func.attr == "route_kwargs"
            ):
                return True
    return False


def _mentions_501(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr == "HTTP_501_NOT_IMPLEMENTED":
            return True
        if isinstance(child, ast.Name) and child.id == "HTTP_501_NOT_IMPLEMENTED":
            return True
        if isinstance(child, ast.keyword) and child.arg == "status_code":
            if isinstance(child.value, ast.Constant) and child.value.value == 501:
                return True
    return False


def find_violations(source: str, filename: str = "<memory>") -> list[str]:
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        decorators = _route_decorators(node)
        if not decorators or not _mentions_501(node):
            continue
        if not any(_is_deprecated(decorator) for decorator in decorators):
            violations.append(f"{filename}:{node.lineno} {node.name}")
    return violations


def test_no_501_outside_deprecated_routes() -> None:
    violations: list[str] = []
    files = sorted(HTTP_DIR.rglob("*.py"))
    assert files
    for path in files:
        violations += find_violations(path.read_text(encoding="utf-8"), str(path.name))
    assert violations == [], "Routes answering 501 must be deprecated: " + ", ".join(violations)


def test_scanner_flags_and_accepts() -> None:
    flagged = """
@router.post("/x")
async def x():
    raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED)

@router.get("/y")
def y():
    return Response(status_code=501)
"""
    assert find_violations(flagged) == ["<memory>:3 x", "<memory>:7 y"]
    accepted = """
@router.post("/x", deprecated=True)
async def x():
    raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED)

@router.post("/y", **SCAFFOLD.route_kwargs())
async def y():
    raise HTTPException(status_code=HTTP_501_NOT_IMPLEMENTED)

def helper():
    return status.HTTP_501_NOT_IMPLEMENTED

@router.post("/z", deprecated=False, **other)
async def z():
    return 200
"""
    assert find_violations(accepted) == []
    not_deprecated = """
@router.post("/x", deprecated=False)
async def x():
    raise HTTPException(status_code=501)
"""
    assert find_violations(not_deprecated) == ["<memory>:3 x"]
