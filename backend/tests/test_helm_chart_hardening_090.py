"""Chart review points from 0.8.0, fixed in 0.9.0 (D1).

- the frontend gets only its own ConfigMap and an optional frontend.existingSecret, never
  the backend Secret or ConfigMap;
- an MCP host of its own needs its own TLS secret (no fallback to the API certificate);
- PgBouncer may reach only data stores with kind: postgres;
- the worker multiprocess metrics directory is a size-limited emptyDir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from tests.helm_support import (
    CHART_DIR,
    all_values_files,
    containers,
    pod_specs,
    render_chart,
    render_failure,
    values_file,
)

CI_VALUES = values_file("ci/all-features-values.yaml")


def _by(objects: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    return {o["metadata"]["name"]: o for o in objects if o.get("kind") == kind}


def _frontend(objects: list[dict[str, Any]]) -> dict[str, Any]:
    return containers(_by(objects, "Deployment")["rudix-frontend"])[0]


def test_frontend_never_receives_the_backend_secret_or_configmap() -> None:
    for files in ([], *([path] for path in all_values_files())):
        objects = render_chart(files)
        env_from = _frontend(objects)["envFrom"]
        assert env_from[0] == {"configMapRef": {"name": "rudix-frontend"}}, files
        refs = [ref for item in env_from for ref in item.values()]
        assert {"name": "rudix-config"} not in refs
        for item in env_from:
            if "secretRef" in item:
                assert item["secretRef"]["name"] not in {
                    "rudix-ci-app-env",
                    "rudix-staging-app-env",
                    "rudix-production-app-env",
                }
    default = _frontend(render_chart([]))["envFrom"]
    assert default == [{"configMapRef": {"name": "rudix-frontend"}}]
    custom = _frontend(render_chart([], {"frontend.existingSecret": "web-secrets"}))["envFrom"]
    assert custom[-1] == {"secretRef": {"name": "web-secrets"}}
    # The backend workloads keep the shared ConfigMap and the backend Secret.
    api = containers(_by(render_chart([CI_VALUES]), "Deployment")["rudix-api"])[0]
    assert {"secretRef": {"name": "rudix-ci-app-env"}} in api["envFrom"]


def test_values_files_declare_frontend_existing_secret() -> None:
    defaults = yaml.safe_load((CHART_DIR / "values.yaml").read_text())
    assert defaults["frontend"]["existingSecret"] == ""
    for name in ("values-staging.yaml", "values-production.yaml"):
        assert yaml.safe_load((CHART_DIR / name).read_text())["frontend"]["existingSecret"] == ""


def _mcp_ingress(objects: list[dict[str, Any]]) -> dict[str, Any]:
    return _by(objects, "Ingress")["rudix-mcp"]


def test_mcp_host_of_its_own_requires_its_own_tls_secret() -> None:
    base = {"ingress.enabled": "true", "mcp.enabled": "true"}
    message = render_failure(
        [], {**base, "ingress.mcp.host": "mcp.rudix.invalid", "ingress.mcp.tlsSecretName": ""}
    )
    assert "set ingress.mcp.tlsSecretName" in message
    own = render_chart(
        [], {**base, "ingress.mcp.host": "mcp.rudix.invalid", "ingress.mcp.tlsSecretName": "m"}
    )
    assert _mcp_ingress(own)["spec"]["tls"][0]["secretName"] == "m"
    # No own host, or the API host itself: the API certificate covers it.
    shared = render_chart([], base)
    tls = _mcp_ingress(shared)["spec"]["tls"][0]
    assert (tls["secretName"], tls["hosts"]) == ("rudix-api-tls", ["api.rudix.invalid"])
    same = render_chart([], {**base, "ingress.mcp.host": "api.rudix.invalid"})
    assert _mcp_ingress(same)["spec"]["tls"][0]["secretName"] == "rudix-api-tls"
    # MCP off: no MCP ingress and no requirement.
    off = render_chart([], {"ingress.enabled": "true", "ingress.mcp.host": "mcp.rudix.invalid"})
    assert "rudix-mcp" not in _by(off, "Ingress")


def _datastore_clients(objects: list[dict[str, Any]], name: str) -> list[str]:
    policy = _by(objects, "NetworkPolicy")[f"rudix-datastore-{name}"]
    expressions = policy["spec"]["ingress"][0]["from"][0]["podSelector"]["matchExpressions"]
    return list(expressions[0]["values"])


def test_pgbouncer_reaches_only_postgres_data_stores(tmp_path: Path) -> None:
    objects = render_chart([CI_VALUES])
    assert "pgbouncer" in _datastore_clients(objects, "postgres")
    assert "pgbouncer" not in _datastore_clients(objects, "redis")
    assert "api" in _datastore_clients(objects, "redis")
    # The pooler's own policy lists the application pods, not itself.
    pooler = _by(objects, "NetworkPolicy")["rudix-pgbouncer"]
    assert "pgbouncer" not in str(pooler["spec"]["ingress"])
    untyped = tmp_path / "untyped.yaml"
    untyped.write_text(
        "networkPolicy:\n  dataStores:\n    - name: pg\n      podSelector: {app: pg}\n"
        "      ports: [{port: 5432, protocol: TCP}]\n"
    )
    assert "pgbouncer" not in _datastore_clients(render_chart([CI_VALUES, str(untyped)]), "pg")
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "networkPolicy:\n  dataStores:\n    - name: pg\n      kind: mysql\n"
        "      podSelector: {app: pg}\n      ports: [{port: 5432, protocol: TCP}]\n"
    )
    assert 'has kind "mysql"' in render_failure([CI_VALUES, str(bad)])


def test_worker_metrics_directory_is_a_size_limited_empty_dir() -> None:
    objects = render_chart([CI_VALUES])
    workers = [d for name, d in _by(objects, "Deployment").items() if "worker-" in name]
    assert workers
    for deployment in workers:
        spec = pod_specs(deployment)[0]
        volumes = {v["name"]: v for v in spec["volumes"]}
        assert volumes["metrics-multiproc"]["emptyDir"] == {"sizeLimit": "64Mi"}
        container = spec["containers"][0]
        mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
        assert mounts["metrics-multiproc"] == "/tmp/rudix-prometheus"
        env = {e["name"]: e.get("value") for e in container["env"]}
        assert env["PROMETHEUS_MULTIPROC_DIR"] == "/tmp/rudix-prometheus"
    plain = render_chart([])
    for name, deployment in _by(plain, "Deployment").items():
        if "worker-" in name:
            names = {v["name"] for v in pod_specs(deployment)[0]["volumes"]}
            assert "metrics-multiproc" not in names
