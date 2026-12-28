from __future__ import annotations

import base64
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import ConnectorOAuthClientSettings, settings
from app.domains.connectors.schemas.connectors import ConnectedAccountRequest, ProviderOAuthConfig
from app.domains.connectors.schemas.credentials import OAuthTokenResponse
from app.domains.connectors.services.oauth_lifecycle import (
    OAuthLifecycleError,
    OAuthUnavailableError,
    find_oauth_client,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    default_provider_registry,
)


class HttpOAuthTokenClient:
    def __init__(
        self,
        *,
        provider_registry: ProviderRegistry | None = None,
        client_settings: list[ConnectorOAuthClientSettings] | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.provider_registry = provider_registry or default_provider_registry
        self.client_settings = (
            client_settings
            if client_settings is not None
            else list(settings.connector_oauth_clients)
        )
        self.timeout_seconds = timeout_seconds or settings.dependency_read_timeout_seconds

    async def exchange_code(
        self,
        *,
        provider_key: str,
        code: str,
        redirect_uri: str,
        scopes: list[str],
        config: dict[str, Any] | None = None,
        code_verifier: str | None = None,
        state: str | None = None,
        oauth: ProviderOAuthConfig | None = None,
    ) -> OAuthTokenResponse:
        """``oauth`` replaces the sign-in of the connection (a member links an account)."""
        client_config = self._require_client(provider_key)
        oauth = oauth or self.provider_registry.require(provider_key).oauth
        if oauth is None:
            raise OAuthLifecycleError("connector provider does not support OAuth")
        use_basic_auth = oauth.token_endpoint_auth_method == "client_secret_basic"
        payload: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        }
        if code_verifier is not None:
            payload["code_verifier"] = code_verifier
        if "scope" in oauth.exchange_sends:
            payload["scope"] = oauth.scope_separator.join(scopes)
        if "state" in oauth.exchange_sends and state is not None:
            payload["state"] = state
        if not use_basic_auth:
            payload["client_id"] = client_config.client_id or ""
            payload["client_secret"] = client_config.client_secret.get_secret_value()
        return await self._post_token(
            oauth,
            _endpoint(oauth, oauth.token_endpoint, config),
            payload,
            basic_auth=_basic_auth_header(client_config) if use_basic_auth else None,
        )

    async def refresh(
        self,
        *,
        provider_key: str,
        refresh_token: str,
        scopes: list[str],
        config: dict[str, Any] | None = None,
    ) -> OAuthTokenResponse:
        client_config = self._require_client(provider_key)
        provider = self.provider_registry.require(provider_key)
        if provider.oauth is None:
            raise OAuthLifecycleError("connector provider does not support OAuth")
        use_basic_auth = provider.oauth.token_endpoint_auth_method == "client_secret_basic"
        payload: dict[str, str] = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        if not use_basic_auth:
            payload["client_id"] = client_config.client_id or ""
            payload["client_secret"] = client_config.client_secret.get_secret_value()
        if scopes and provider.oauth.refresh_sends_scope:
            payload["scope"] = provider.oauth.scope_separator.join(scopes)
        return await self._post_token(
            provider.oauth,
            _endpoint(provider.oauth, provider.oauth.token_endpoint, config),
            payload,
            basic_auth=_basic_auth_header(client_config) if use_basic_auth else None,
        )

    async def fetch_accessible_resources(
        self,
        *,
        access_token: str,
        endpoint: str,
    ) -> list[dict]:
        """Fetch the list of accessible cloud resources for a given access token.

        Used by Atlassian (Confluence/Jira) to resolve the cloud_id after token exchange.
        Returns a list of resource dicts, each containing at minimum "id" and "url".
        """
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            try:
                response = await client.get(endpoint, headers=headers)
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise OAuthLifecycleError(
                    f"accessible-resources endpoint returned HTTP {exc.response.status_code}"
                ) from exc
            except httpx.RequestError as exc:
                raise OAuthLifecycleError("accessible-resources endpoint is unreachable") from exc
        data = response.json()
        if not isinstance(data, list):
            raise OAuthLifecycleError(
                "accessible-resources endpoint returned an unexpected payload"
            )
        return data

    async def fetch_connected_account(
        self, *, access_token: str, request: ConnectedAccountRequest
    ) -> dict[str, str]:
        """The values of the account a new token is for, such as its id."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.request(
                    "GET" if request.body is None else "POST",
                    request.endpoint,
                    json=request.body,
                    headers={**request.headers, "Authorization": f"Bearer {access_token}"},
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OAuthLifecycleError("the account of the sign-in could not be read") from exc
        found = {name: _at_path(data, path) for name, path in request.fields.items()}
        return {name: value for name, value in found.items() if value}

    async def revoke(
        self,
        *,
        provider_key: str,
        token: str,
        token_type_hint: str,
        config: dict[str, Any] | None = None,
    ) -> None:
        client_config = self._require_client(provider_key)
        provider = self.provider_registry.require(provider_key)
        if provider.oauth is None or provider.oauth.revoke_endpoint is None:
            return
        endpoint = _endpoint(provider.oauth, provider.oauth.revoke_endpoint, config)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            try:
                response = await client.send(
                    _revoke_request(
                        client,
                        provider.oauth,
                        endpoint,
                        client_config,
                        token=token,
                        token_type_hint=token_type_hint,
                    )
                )
            except httpx.RequestError as exc:
                raise OAuthUnavailableError("OAuth revoke endpoint is unreachable") from exc
        # 4xx: the token is already invalid or expired, which is fine.
        if response.is_server_error:
            raise OAuthUnavailableError(
                f"OAuth revoke endpoint is unavailable (HTTP {response.status_code})"
            )

    def _require_client(self, provider_key: str) -> ConnectorOAuthClientSettings:
        client_config = find_oauth_client(self.client_settings, provider_key)
        if client_config is None:
            raise OAuthLifecycleError("connector OAuth client is not configured")
        return client_config

    async def _post_token(
        self,
        oauth: ProviderOAuthConfig,
        token_endpoint: str,
        payload: dict[str, Any],
        *,
        basic_auth: str | None = None,
    ) -> OAuthTokenResponse:
        headers = {"Accept": "application/json", **oauth.token_request_headers}
        if basic_auth:
            headers["Authorization"] = f"Basic {basic_auth}"
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            try:
                if oauth.token_request_format == "json":
                    response = await client.post(token_endpoint, json=payload, headers=headers)
                else:
                    response = await client.post(token_endpoint, data=payload, headers=headers)
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else None
                provider_error = (
                    _extract_provider_error_code(exc.response) if exc.response else None
                )
                if status_code is None:
                    raise OAuthLifecycleError("OAuth token endpoint rejected the request") from exc
                # 409: the same token is being refreshed right now (Airtable).
                if status_code >= 500 or status_code in (408, 409, 429):
                    raise OAuthUnavailableError(
                        f"OAuth token endpoint is unavailable (HTTP {status_code})"
                    ) from exc
                if provider_error is not None:
                    raise OAuthLifecycleError(
                        f"OAuth token endpoint rejected the request (HTTP {status_code}: {provider_error})"
                    ) from exc
                raise OAuthLifecycleError(
                    f"OAuth token endpoint rejected the request (HTTP {status_code})"
                ) from exc
            except httpx.RequestError as exc:
                raise OAuthUnavailableError("OAuth token endpoint is unreachable") from exc
            try:
                data = response.json()
            except ValueError as exc:
                raise OAuthUnavailableError("OAuth token endpoint sent no JSON") from exc
        if not isinstance(data, dict):
            raise OAuthLifecycleError("OAuth token endpoint returned an invalid payload")
        # Some providers (Slack, GitHub) report a rejected code with HTTP 200.
        if not data.get("access_token") and isinstance(data.get("error"), str):
            raise OAuthLifecycleError(
                f"OAuth token endpoint rejected the request ({data['error'][:64]})"
            )
        return _token_response(oauth, data)


def _revoke_request(
    client: httpx.AsyncClient,
    oauth: ProviderOAuthConfig,
    endpoint: str,
    client_config: ConnectorOAuthClientSettings,
    *,
    token: str,
    token_type_hint: str,
) -> httpx.Request:
    client_id = client_config.client_id or ""
    style = oauth.revoke_style
    if style in ("bearer_post", "bearer_delete"):
        method = "POST" if style == "bearer_post" else "DELETE"
        return client.build_request(method, endpoint, headers={"Authorization": f"Bearer {token}"})
    if style in ("client_delete", "client_post"):
        return client.build_request(
            "DELETE" if style == "client_delete" else "POST",
            endpoint.replace("{client_id}", quote(client_id, safe="")),
            headers={
                "Authorization": f"Basic {_basic_auth_header(client_config)}",
                "Accept": "application/json",
                **oauth.token_request_headers,
            },
            json={"access_token" if style == "client_delete" else "token": token},
        )
    if style == "client_form":
        return client.build_request(
            "POST",
            endpoint,
            headers={"Authorization": f"Basic {_basic_auth_header(client_config)}"},
            data={"token": token},
        )
    if style == "access_json":
        return client.build_request(
            "POST",
            endpoint,
            json={
                "accessToken": token,
                "clientId": client_id,
                "clientSecret": client_config.client_secret.get_secret_value(),
            },
        )
    fields = {
        "token": token,
        "token_type_hint": token_type_hint,
        "client_id": client_id,
        "client_secret": client_config.client_secret.get_secret_value(),
    }
    if style == "json":
        return client.build_request("POST", endpoint, json=fields)
    return client.build_request("POST", endpoint, data=fields)


def _endpoint(oauth: ProviderOAuthConfig, endpoint: str, config: dict[str, Any] | None) -> str:
    try:
        return oauth.resolve_endpoint(endpoint, config)
    except ValueError as exc:
        raise OAuthLifecycleError(str(exc)) from exc


def _at_path(data: dict[str, Any], path: str) -> str | None:
    value: Any = data
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return str(value) if isinstance(value, str | int) else None


def _token_response(oauth: ProviderOAuthConfig, data: dict[str, Any]) -> OAuthTokenResponse:
    response = OAuthTokenResponse.model_validate({**data, "metadata": {}})
    metadata = {
        key: value
        for key, path in oauth.token_metadata_fields.items()
        if (value := _at_path(data, path)) is not None
    }
    updates: dict[str, Any] = {"metadata": metadata}
    if response.scope is not None and oauth.scope_separator != " ":
        updates["scope"] = response.scope.replace(oauth.scope_separator, " ")
    if oauth.account_id_field and (account := _at_path(data, oauth.account_id_field)):
        updates["provider_account_id"] = account
    return response.model_copy(update=updates)


def _basic_auth_header(client_config: ConnectorOAuthClientSettings) -> str:
    raw = f"{client_config.client_id or ''}:{client_config.client_secret.get_secret_value()}"
    return base64.b64encode(raw.encode()).decode()


def _extract_provider_error_code(response: httpx.Response | None) -> str | None:
    if response is None:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if not isinstance(error, str):
        return None
    cleaned = error.strip()
    return cleaned or None
