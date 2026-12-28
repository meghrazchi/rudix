"""Coverage for settings validators (mcp, enums, auth, connectors, graph, ...)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.core.config import Settings
from app.core.settings.enums import MCPExternalServerSettings


def make(**kwargs: Any) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def bad(match: str, **kwargs: Any) -> None:
    with pytest.raises(ValueError, match=match):
        make(**kwargs)


PROD: dict[str, Any] = {
    "api_base_url": "https://api.example.com",
    "frontend_base_url": "https://app.example.com",
}


def server(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"server_id": "srv", "base_url": "https://mcp.example.com"}
    base.update(kw)
    return base


def test_external_server_list_validators() -> None:
    s = MCPExternalServerSettings.model_validate(
        server(allow_tools="a, b,a,,", read_only_tools=None, required_roles="Admin,admin")
    )
    assert s.allow_tools == ["a", "b"]
    assert s.read_only_tools == []
    assert s.required_roles == ["admin"]
    s2 = MCPExternalServerSettings.model_validate(
        server(allow_tools=["x", "y"], required_roles=["owner", " "])
    )
    assert s2.allow_tools == ["x", "y"]
    assert s2.required_roles == ["owner"]
    with pytest.raises(ValueError, match="comma-separated"):
        MCPExternalServerSettings.model_validate(server(allow_tools=5))
    with pytest.raises(ValueError, match="comma-separated"):
        MCPExternalServerSettings.model_validate(server(required_roles=5))
    with pytest.raises(ValueError, match="unsupported required role"):
        MCPExternalServerSettings.model_validate(server(required_roles="root"))
    with pytest.raises(ValueError, match="at least one role"):
        MCPExternalServerSettings.model_validate(server(required_roles=[]))
    assert (
        MCPExternalServerSettings.model_validate(server(required_roles=None)).required_roles == []
    )


def test_external_server_consistency() -> None:
    with pytest.raises(ValueError, match="auth_token is required"):
        MCPExternalServerSettings.model_validate(server(auth_type="bearer"))
    with pytest.raises(ValueError, match="auth_header_name is required"):
        MCPExternalServerSettings.model_validate(server(auth_type="header"))
    with pytest.raises(ValueError, match="auth_header_value is required"):
        MCPExternalServerSettings.model_validate(server(auth_type="header", auth_header_name="X-K"))
    with pytest.raises(ValueError, match="both read_only_tools and side_effect_tools"):
        MCPExternalServerSettings.model_validate(
            server(allow_tools="a", read_only_tools="a", side_effect_tools="a")
        )
    with pytest.raises(ValueError, match="must also exist in allow_tools"):
        MCPExternalServerSettings.model_validate(server(allow_tools="a", read_only_tools="b"))
    ok = MCPExternalServerSettings.model_validate(
        server(auth_type="bearer", auth_token="tok", allow_tools="a", read_only_tools="a")
    )
    assert ok.read_only_tools == ["a"]


def test_mcp_dev_roles_and_capabilities() -> None:
    assert make(mcp_dev_principal_roles=None).mcp_dev_principal_roles == []
    roles = make(mcp_dev_principal_roles=["Admin", "admin", " "]).mcp_dev_principal_roles
    assert roles == ["admin"]
    assert make(mcp_dev_principal_roles="owner,viewer").mcp_dev_principal_roles == [
        "owner",
        "viewer",
    ]
    bad("comma-separated", mcp_dev_principal_roles=3)
    bad("unsupported mcp_dev_principal_role", mcp_dev_principal_roles="root")
    assert make(mcp_capabilities_admin="a.b, A.b,c_d").mcp_capabilities_admin == ["a.b", "c_d"]
    assert make(mcp_capabilities_viewer=["x-y", ""]).mcp_capabilities_viewer == ["x-y"]
    bad("comma-separated", mcp_capabilities_admin=3)
    bad("invalid MCP capability", mcp_capabilities_admin="bad cap!")
    bad("at least one capability", mcp_capabilities_admin="")
    assert make(mcp_capabilities_admin=None).mcp_capabilities_admin == []


def test_mcp_external_servers_parsing() -> None:
    assert make(mcp_external_servers=None).mcp_external_servers == []
    assert make(mcp_external_servers="  ").mcp_external_servers == []
    parsed = make(mcp_external_servers='[{"server_id":"aa","base_url":"https://x.io"}]')
    assert parsed.mcp_external_servers[0].server_id == "aa"
    bad("valid JSON", mcp_external_servers="{nope")
    bad("must be an array", mcp_external_servers='{"a":1}')
    bad("JSON array or list", mcp_external_servers=3)
    bad("duplicate external MCP server_id", mcp_external_servers=[server(), server()])


def test_validate_mcp_settings_rules() -> None:
    bad(
        "only allowed in development",
        environment="production",
        **PROD,
        feature_enable_mcp=True,
        mcp_transport="stdio",
    )
    dev = {"feature_enable_mcp": True, "mcp_transport": "stdio", "environment": "development"}
    bad("mcp_dev_principal_user_id is required", **dev)
    bad("organization_id is required", **dev, mcp_dev_principal_user_id="u-1")
    bad(
        "mcp_dev_principal_roles is required",
        **dev,
        mcp_dev_principal_user_id="u-1",
        mcp_dev_principal_organization_id="o-1",
    )
    http = {"feature_enable_mcp": True, "mcp_transport": "streamable_http"}
    bad("must not be empty", **http, mcp_http_host="   ")
    bad(
        "only allowed in development or test",
        **http,
        environment="staging",
        **PROD,
        mcp_require_bearer_auth=False,
    )
    noauth = {**http, "mcp_require_bearer_auth": False, "environment": "development"}
    bad("mcp_dev_principal_user_id is required", **noauth)
    bad("organization_id is required", **noauth, mcp_dev_principal_user_id="u-1")
    bad(
        "mcp_dev_principal_roles is required",
        **noauth,
        mcp_dev_principal_user_id="u-1",
        mcp_dev_principal_organization_id="o-1",
    )
    bad("requires at least one enabled", feature_enable_external_mcp_connectors=True)
    bad(
        "require auth_type=bearer or auth_type=header",
        feature_enable_external_mcp_connectors=True,
        environment="staging",
        **PROD,
        mcp_external_servers=[server()],
    )


def test_cors_origins_validator() -> None:
    bad("cors_origins", cors_origins=5)
    assert make(cors_origins=None).cors_origins
    assert [str(u) for u in make(cors_origins=[" http://a.io ", ""]).cors_origins] == [
        "http://a.io/"
    ]
    parsed = make(cors_origins="http://a.io, ,http://b.io").cors_origins
    assert [str(u) for u in parsed] == ["http://a.io/", "http://b.io/"]


def test_auth_cookie_and_provider_rules() -> None:
    bad("one of: lax, strict, none", app_auth_cookie_same_site="weird")
    s = make(
        app_auth_cookie_same_site=" LAX ",
        app_auth_cookie_path="  ",
        app_auth_cookie_domain="  ",
        app_auth_session_hint_cookie_domain="  ",
    )
    assert s.app_auth_cookie_same_site == "lax"
    assert s.app_auth_cookie_path == "/api/v1/auth"
    assert s.app_auth_cookie_domain is None
    assert s.app_auth_session_hint_cookie_domain is None
    s = make(app_auth_cookie_domain=" a.io ", app_auth_session_hint_cookie_domain=" b.io ")
    assert s.app_auth_cookie_domain == "a.io"
    assert s.app_auth_session_hint_cookie_domain == "b.io"
    bad(
        "must be true when app_auth_cookie_same_site=none",
        app_auth_cookie_same_site="none",
        app_auth_cookie_secure=False,
    )
    bad(
        "must be true in production", environment="production", **PROD, app_auth_cookie_secure=False
    )
    bad("app_auth_secret is required", app_auth_secret="  ")
    for prov in ("clerk", "supabase"):
        base: dict[str, Any] = {"auth_provider": prov}
        bad(f"{prov}_jwks_url is required", **base)
        base[f"{prov}_jwks_url"] = "https://j.example.com/jwks"
        bad(f"{prov}_jwt_issuer is required", **base)
        base[f"{prov}_jwt_issuer"] = "https://iss.example.com"
        bad(f"{prov}_jwt_audience is required", **base)


def test_connector_oauth_clients_parsing() -> None:
    assert make(connector_oauth_clients=None).connector_oauth_clients == []
    assert make(connector_oauth_clients=" ").connector_oauth_clients == []
    client = {"provider_key": "notion", "client_id": "i", "client_secret": "s"}
    ok = make(connector_oauth_clients=[client])
    assert ok.connector_oauth_clients[0].provider_key == "notion"
    assert make(connector_oauth_clients=json.dumps([client])).connector_oauth_clients
    bad("valid JSON", connector_oauth_clients="{x")
    bad("must be an array", connector_oauth_clients='{"a":1}')
    bad("JSON array or list", connector_oauth_clients=4)
    bad("duplicate connector OAuth", connector_oauth_clients=[client, client])
    assert make(connector_rollout_stage="off").feature_enable_connectors is False


def test_graph_validators() -> None:
    allow = make(graph_rag_relation_type_allowlist=["a", " b ", "a", ""])
    assert allow.graph_rag_relation_type_allowlist == ["A", "B"]
    bad("comma-separated", graph_rag_relation_type_allowlist=3)
    bad("at least one value", graph_rag_relation_type_allowlist=None)
    bad("at least one value", graph_rag_relation_type_allowlist="")
    assert make(neo4j_uri=None).neo4j_uri is None
    assert make(neo4j_uri="  ").neo4j_uri is None
    assert make(neo4j_uri=" bolt://h:7687 ").neo4j_uri == "bolt://h:7687"
    bad("neo4j_uri must start with", neo4j_uri="http://h")
    bad("neo4j_uri is required", enterprise_graph_enabled=True)
    bad(
        "neo4j_username is required",
        enterprise_graph_enabled=True,
        neo4j_uri="bolt://h",
        neo4j_username="",
    )
    bad(
        "neo4j_password is required",
        enterprise_graph_enabled=True,
        neo4j_uri="bolt://h",
        neo4j_username="u",
    )


def test_ai_storage_obs_rag_celery_validators() -> None:
    assert make(openai_llm_model=" gpt-x ").openai_llm_model == "gpt-x"
    bad("whitespace", openai_llm_model="gpt x")
    bad(
        "openai_api_key is required",
        feature_enable_llm=True,
        llm_default_provider="openai",
        openai_api_key=None,
    )
    bad(
        "local_embedding_base_url is required",
        feature_enable_embeddings=True,
        embedding_default_provider="local",
    )
    bad("qdrant_collection must contain", qdrant_collection="a b")
    bad("must be lowercase", object_storage_bucket="AbC")
    bad("invalid separator", object_storage_bucket="a..b")
    bad("invalid characters", object_storage_bucket="a_b")
    bad("malware_scan_max_bytes", malware_scan_max_bytes=10**12)
    bad("malware_scan_enabled must be true", malware_scan_required=True, malware_scan_enabled=False)
    bad(
        "bypass_on_unavailable must be false",
        environment="production",
        **PROD,
        malware_scan_required=True,
        malware_scan_enabled=True,
        malware_scan_bypass_on_unavailable=True,
    )
    assert make(sentry_release="  ").sentry_release is None
    assert make(sentry_release=" r1 ").sentry_release == "r1"
    assert make(sentry_release=None).sentry_release is None
    bad("must not be empty", document_index_version=" ")
    bad("may contain only", document_index_version="a b!")
    bad("queue names must not be empty", celery_queue_evaluations=" ")
    bad("queue names may contain only", celery_queue_evaluations="a b")
