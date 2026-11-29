"""SCIM 2.0 discovery endpoints (RFC 7644 section 4) and the unsupported Groups resource.

``ServiceProviderConfig``, ``ResourceTypes``, and ``Schemas`` describe exactly what the Users
endpoints implement (0.9.0, R09-10): PATCH yes, bulk/sort/etag/changePassword no, filter
with ``maxResults`` 200, and only the User resource. They contain no tenant data and stay
readable without a token, as before. ``/Groups`` answers a SCIM ``404`` (Groups are not
supported) after authenticating the token, so IdPs see a well-formed error.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from fastapi.params import Depends
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.domains.scim.services.scim_service import MAX_PAGE_SIZE
from app.interfaces.http.scim_common import ScimError, ScimRoute, authenticate_scim, scim_json

router = APIRouter(prefix="/scim/v2", tags=["scim"], route_class=ScimRoute)

USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/api/v1/scim/v2"


def _attribute(
    name: str,
    *,
    type_: str = "string",
    required: bool = False,
    mutability: str = "readWrite",
    uniqueness: str = "none",
    case_exact: bool = False,
    multi_valued: bool = False,
    sub_attributes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    attribute: dict[str, Any] = {
        "name": name,
        "type": type_,
        "multiValued": multi_valued,
        "required": required,
        "caseExact": case_exact,
        "mutability": mutability,
        "returned": "default",
        "uniqueness": uniqueness,
    }
    if sub_attributes is not None:
        attribute["subAttributes"] = sub_attributes
    return attribute


def user_schema(base_url: str) -> dict[str, Any]:
    """The User attributes Rudix stores (a subset of RFC 7643 section 4.1)."""
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Schema"],
        "id": USER_SCHEMA,
        "name": "User",
        "description": "User account",
        "attributes": [
            _attribute("userName", required=True, uniqueness="server"),
            _attribute("displayName"),
            _attribute(
                "name",
                type_="complex",
                sub_attributes=[
                    _attribute("formatted"),
                    _attribute("givenName"),
                    _attribute("familyName"),
                ],
            ),
            _attribute("active", type_="boolean"),
            _attribute(
                "emails",
                type_="complex",
                multi_valued=True,
                sub_attributes=[
                    _attribute("value"),
                    _attribute("type"),
                    _attribute("primary", type_="boolean"),
                ],
            ),
            _attribute("externalId", case_exact=True),
        ],
        "meta": {"resourceType": "Schema", "location": f"{base_url}/Schemas/{USER_SCHEMA}"},
    }


def user_resource_type(base_url: str) -> dict[str, Any]:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"],
        "id": "User",
        "name": "User",
        "endpoint": "/Users",
        "description": "User account",
        "schema": USER_SCHEMA,
        "schemaExtensions": [],
        "meta": {"resourceType": "ResourceType", "location": f"{base_url}/ResourceTypes/User"},
    }


def _list(resources: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schemas": [_LIST_SCHEMA],
        "totalResults": len(resources),
        "startIndex": 1,
        "itemsPerPage": len(resources),
        "Resources": resources,
    }


@router.get("/ServiceProviderConfig")
async def service_provider_config(request: Request) -> JSONResponse:
    payload = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": MAX_PAGE_SIZE},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [
            {
                "name": "OAuth Bearer Token",
                "description": "Authentication scheme using the OAuth Bearer Token standard.",
                "specUri": "http://www.rfc-editor.org/info/rfc6750",
                "type": "oauthbearertoken",
                "primary": True,
            }
        ],
        "meta": {
            "resourceType": "ServiceProviderConfig",
            "location": f"{_base_url(request)}/ServiceProviderConfig",
        },
    }
    return scim_json(payload)


@router.get("/ResourceTypes")
async def resource_types(request: Request) -> JSONResponse:
    return scim_json(_list([user_resource_type(_base_url(request))]))


@router.get("/ResourceTypes/{resource_type}")
async def resource_type(resource_type: str, request: Request) -> JSONResponse:
    if resource_type != "User":
        raise ScimError(status.HTTP_404_NOT_FOUND, "Resource type not found.")
    return scim_json(user_resource_type(_base_url(request)))


@router.get("/Schemas")
async def schemas(request: Request) -> JSONResponse:
    return scim_json(_list([user_schema(_base_url(request))]))


@router.get("/Schemas/{schema_id}")
async def schema(schema_id: str, request: Request) -> JSONResponse:
    if schema_id != USER_SCHEMA:
        raise ScimError(status.HTTP_404_NOT_FOUND, "Schema not found.")
    return scim_json(user_schema(_base_url(request)))


@router.get("/Groups")
async def list_groups(
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    await authenticate_scim(authorization, db_session)
    raise ScimError(status.HTTP_404_NOT_FOUND, "Groups are not supported.")


@router.get("/Groups/{group_id}")
async def get_group(
    group_id: str,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    await authenticate_scim(authorization, db_session)
    raise ScimError(status.HTTP_404_NOT_FOUND, "Groups are not supported.")


__all__ = ["router", "user_resource_type", "user_schema"]
