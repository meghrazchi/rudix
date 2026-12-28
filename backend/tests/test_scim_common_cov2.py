import os

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from starlette.exceptions import HTTPException as StarletteHTTPException

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.interfaces.http.scim_common import SCIM_CONTENT_TYPE, ScimRoute, _http_detail


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("plain message", "plain message"),
        ({"message": "from a dict"}, "from a dict"),
        ({"message": 5}, "Request failed."),
        ({"code": "x"}, "Request failed."),
        ("", "Request failed."),
        (None, "Request failed."),
    ],
)
def test_http_detail_reduces_any_detail_to_a_safe_message(detail: object, expected: str) -> None:
    exc = StarletteHTTPException(status_code=400, detail=detail)  # type: ignore[arg-type]
    exc.detail = detail  # type: ignore[assignment]
    assert _http_detail(exc) == expected


@pytest.mark.asyncio
async def test_scim_route_answers_http_errors_in_the_scim_error_schema() -> None:
    router = APIRouter(route_class=ScimRoute)

    @router.get("/forbidden")
    async def forbidden() -> None:
        raise HTTPException(
            status_code=403, detail={"message": "Not allowed here"}, headers={"X-Reason": "scope"}
        )

    @router.get("/typed/{count}")
    async def typed(count: int) -> dict[str, int]:
        return {"count": count}

    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://scim") as client:
        denied = await client.get("/forbidden")
        assert denied.status_code == 403
        assert denied.headers["content-type"].startswith(SCIM_CONTENT_TYPE)
        assert denied.headers["x-reason"] == "scope"
        assert denied.json()["detail"] == "Not allowed here"
        assert denied.json()["status"] == "403"
        assert denied.json()["schemas"]

        invalid = await client.get("/typed/not-a-number")
        assert invalid.status_code == 400
        assert invalid.json()["scimType"] == "invalidSyntax"

        assert (await client.get("/typed/3")).json() == {"count": 3}
