# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/chunking-profiles"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("get", "", None),
        ("put", "", {"name": "renamed"}),
        ("delete", "", None),
        ("post", "/set-default", None),
    ],
)
async def test_malformed_profile_id_is_unprocessable(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    suffix: str,
    body: dict[str, str] | None,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_chunking_profiles", True)
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    kwargs = {"json": body} if body is not None else {}
    resp = await getattr(cov_client, method)(
        f"{BASE}/not-a-uuid{suffix}", headers=headers, **kwargs
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "profile_id must be a valid UUID"
