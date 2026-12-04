"""Admin endpoint for Enterprise Graph (Neo4j) health diagnostics (F279).

GET /admin/graph/health — returns enabled state, connection status, and safe
config metadata. Credentials and URIs with embedded auth are never returned.
With ``include_consistency=true`` it also runs the graph consistency check (R14-01) for the
caller's organization: duplicate keys, orphans and cross-organization edges, counts only.

Auth: owner/admin only.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.clients.neo4j_client import check_neo4j_health, get_driver
from app.core.config import settings
from app.domains.graph.repositories.consistency_repository import check_graph_consistency
from app.domains.graph.schemas.consistency import GraphConsistencyReport
from app.models.enums import OrganizationRole
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/graph", tags=["admin-graph"])

GraphStatus = Literal["connected", "unavailable", "disabled"]


class GraphHealthResponse(BaseModel):
    enabled: bool
    status: GraphStatus
    database: str | None = None
    uri_configured: bool = False
    pool_size: int | None = None
    detail: str | None = None
    consistency: GraphConsistencyReport | None = None


@router.get("/health", response_model=GraphHealthResponse)
async def get_graph_health(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(OrganizationRole.owner.value, OrganizationRole.admin.value)),
    ],
    __: Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))],
    include_consistency: Annotated[
        bool,
        Query(description="Also run the consistency check for the caller's organization."),
    ] = False,
) -> GraphHealthResponse:
    """Return Neo4j Enterprise Graph health status.

    Never exposes credentials, passwords, or URI auth components.
    """
    if not settings.enterprise_graph_enabled:
        return GraphHealthResponse(enabled=False, status="disabled")

    driver_active = get_driver() is not None
    if not driver_active:
        return GraphHealthResponse(
            enabled=True,
            status="unavailable",
            uri_configured=bool(settings.neo4j_uri),
            database=settings.neo4j_database,
            pool_size=settings.neo4j_max_connection_pool_size,
            detail="neo4j_driver_not_initialized",
        )

    healthy = await check_neo4j_health()
    consistency: GraphConsistencyReport | None = None
    if include_consistency and healthy:
        # Never fall back to the all-organizations check from an API request.
        consistency = (
            await check_graph_consistency(principal.organization_id)
            if principal.organization_id
            else GraphConsistencyReport(checked=False, detail="organization_required")
        )
    return GraphHealthResponse(
        enabled=True,
        status="connected" if healthy else "unavailable",
        uri_configured=bool(settings.neo4j_uri),
        database=settings.neo4j_database,
        pool_size=settings.neo4j_max_connection_pool_size,
        detail=None if healthy else "neo4j_query_failed",
        consistency=consistency,
    )
