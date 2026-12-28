"""Helm chart: the Rust document-processing service `docproc` (1.5.0, R15-02).

Off by default; when on, it is internal (ClusterIP, NetworkPolicy admitting only worker pods),
gets its own Secret and settings and never the application ConfigMap or Secret, and serves
/metrics on a separate port that only the monitoring namespace reaches.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.workers.pools import POOL_NAMES
from tests.helm_support import (
    all_values_files,
    assert_common_invariants,
    containers,
    pod_specs,
    render_chart,
    render_failure,
    values_file,
)

CI_VALUES = values_file("ci/all-features-values.yaml")
ENABLED = {
    "docproc.enabled": "true",
    "docproc.existingSecret": "docproc-secret",
    "docproc.s3.endpoint": "http://seaweedfs.storage.svc:9000",
    "docproc.s3.bucket": "documents",
}


def _named(objects: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    return next(
        (o for o in objects if o["kind"] == kind and o["metadata"]["name"] == name),
        None,
    )


def _docproc_objects(objects: list[dict[str, Any]]) -> list[str]:
    return sorted(
        f"{o['kind']}/{o['metadata']['name']}"
        for o in objects
        if "docproc" in o["metadata"]["name"]
    )


@pytest.mark.parametrize(
    "files",
    [[], [values_file("values-staging.yaml")], [values_file("values-production.yaml")]],
)
def test_off_by_default_in_every_environment(files: list[str]) -> None:
    assert _docproc_objects(render_chart(files)) == []


def test_all_features_renders_every_docproc_object() -> None:
    objects = render_chart([CI_VALUES])
    assert_common_invariants(objects)
    assert _docproc_objects(objects) == [
        "Deployment/rudix-docproc",
        "NetworkPolicy/rudix-docproc-egress",
        "NetworkPolicy/rudix-docproc-from-workers",
        "NetworkPolicy/rudix-docproc-metrics-from-monitoring",
        "PodDisruptionBudget/rudix-docproc",
        "ScaledObject/rudix-docproc",
        "Service/rudix-docproc",
        "ServiceMonitor/rudix-docproc-metrics",
    ]


def test_container_contract() -> None:
    objects = render_chart([CI_VALUES])
    deployment = _named(objects, "Deployment", "rudix-docproc")
    assert deployment is not None
    spec = pod_specs(deployment)[0]
    assert spec["automountServiceAccountToken"] is False
    assert spec["securityContext"]["runAsUser"] == 10001
    (container,) = containers(deployment)
    assert container["image"] == "registry.invalid/rudix/docproc:0.8.0"
    assert "command" not in container
    assert container["ports"] == [
        {"name": "http", "containerPort": 8091, "protocol": "TCP"},
        {"name": "metrics", "containerPort": 9091, "protocol": "TCP"},
    ]
    # Never the application ConfigMap or Secret.
    assert "envFrom" not in container
    env = {item["name"]: item for item in container["env"]}
    assert env["DOCPROC_BIND_ADDR"]["value"] == "0.0.0.0:8091"
    assert env["DOCPROC_METRICS_BIND_ADDR"]["value"] == "0.0.0.0:9091"
    assert env["DOCPROC_S3_ENDPOINT"]["value"] == "http://seaweedfs.storage.svc.invalid:9000"
    assert env["DOCPROC_S3_BUCKET"]["value"] == "rudix-ci-documents"
    assert env["DOCPROC_S3_PATH_STYLE"]["value"] == "true"
    assert env["DOCPROC_MAX_CONCURRENT_JOBS"]["value"] == "4"
    for name in ("DOCPROC_SHARED_SECRET", "DOCPROC_S3_ACCESS_KEY", "DOCPROC_S3_SECRET_KEY"):
        ref = env[name]["valueFrom"]["secretKeyRef"]
        assert ref == {"name": "rudix-ci-docproc", "key": name}
    previous = env["DOCPROC_SHARED_SECRET_PREVIOUS"]["valueFrom"]["secretKeyRef"]
    assert previous["optional"] is True
    assert not any("rudix-ci-app-env" in str(item) for item in container["env"])
    assert container["readinessProbe"]["httpGet"] == {"path": "/ready", "port": "http"}
    assert container["livenessProbe"]["httpGet"] == {"path": "/health", "port": "http"}
    assert container["startupProbe"]["httpGet"] == {"path": "/health", "port": "http"}
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert {"name": "tmp", "mountPath": "/tmp"} in container["volumeMounts"]


def test_service_is_cluster_ip_with_http_and_metrics() -> None:
    service = _named(render_chart([CI_VALUES]), "Service", "rudix-docproc")
    assert service is not None
    assert service["spec"]["type"] == "ClusterIP"
    assert [port["name"] for port in service["spec"]["ports"]] == ["http", "metrics"]


def test_only_worker_pods_reach_the_api_port() -> None:
    objects = render_chart([CI_VALUES])
    policy = _named(objects, "NetworkPolicy", "rudix-docproc-from-workers")
    assert policy is not None
    assert policy["spec"]["podSelector"]["matchLabels"]["app.kubernetes.io/component"] == (
        "docproc"
    )
    (rule,) = policy["spec"]["ingress"]
    (source,) = rule["from"]
    (expression,) = source["podSelector"]["matchExpressions"]
    assert set(expression["values"]) == {f"worker-{name}" for name in POOL_NAMES}
    assert rule["ports"] == [{"port": "http", "protocol": "TCP"}]
    assert "namespaceSelector" not in source
    # The ingress controller never reaches docproc.
    assert _named(objects, "NetworkPolicy", "rudix-docproc-from-ingress") is None
    monitoring = _named(objects, "NetworkPolicy", "rudix-docproc-metrics-from-monitoring")
    assert monitoring is not None
    assert monitoring["spec"]["ingress"][0]["ports"] == [{"port": "metrics", "protocol": "TCP"}]


def test_metrics_policy_only_with_metrics_enabled() -> None:
    objects = render_chart(set_values=ENABLED)
    assert _named(objects, "NetworkPolicy", "rudix-docproc-from-workers") is not None
    assert _named(objects, "NetworkPolicy", "rudix-docproc-metrics-from-monitoring") is None
    no_policies = render_chart(set_values={**ENABLED, "networkPolicy.enabled": ""})
    assert not any(o["kind"] == "NetworkPolicy" for o in no_policies)


def test_docproc_reaches_only_object_storage_data_stores(tmp_path: Path) -> None:
    override = tmp_path / "stores.yaml"
    override.write_text(
        "networkPolicy:\n"
        "  dataStores:\n"
        "    - name: seaweedfs\n"
        "      kind: objects\n"
        "      podSelector: {app: seaweedfs}\n"
        "      ports: [{port: 9000, protocol: TCP}]\n"
        "    - name: postgres\n"
        "      kind: postgres\n"
        "      podSelector: {app: postgres}\n"
        "      ports: [{port: 5432, protocol: TCP}]\n"
    )
    objects = render_chart([str(override)], set_values=ENABLED)

    def clients(name: str) -> set[str]:
        policy = _named(objects, "NetworkPolicy", f"rudix-datastore-{name}")
        assert policy is not None
        (source,) = policy["spec"]["ingress"][0]["from"]
        return set(source["podSelector"]["matchExpressions"][0]["values"])

    assert "docproc" in clients("seaweedfs")
    assert "docproc" not in clients("postgres")
    without = render_chart([str(override)])
    policy = _named(without, "NetworkPolicy", "rudix-datastore-seaweedfs")
    assert policy is not None
    assert "docproc" not in str(policy)


def test_docproc_egress_is_dns_and_object_storage_only_r15_07(tmp_path: Path) -> None:
    override = tmp_path / "egress.yaml"
    override.write_text(
        "networkPolicy:\n"
        "  egress:\n"
        "    enabled: true\n"
        "    extraRules:\n"
        "      - to: [{ipBlock: {cidr: 203.0.113.0/24}}]\n"
        "        ports: [{port: 443, protocol: TCP}]\n"
        "  dataStores:\n"
        "    - name: seaweedfs\n"
        "      kind: objects\n"
        "      namespace: storage\n"
        "      podSelector: {app: seaweedfs}\n"
        "      ports: [{port: 9000, protocol: TCP}]\n"
        "    - name: seaweedfs-local\n"
        "      kind: objects\n"
        "      podSelector: {app: seaweedfs-local}\n"
        "      ports: [{port: 9000, protocol: TCP}]\n"
        "    - name: postgres\n"
        "      kind: postgres\n"
        "      podSelector: {app: postgres}\n"
        "      ports: [{port: 5432, protocol: TCP}]\n"
    )
    objects = render_chart([str(override)], set_values=ENABLED)
    policy = _named(objects, "NetworkPolicy", "rudix-docproc-egress")
    assert policy is not None
    spec = policy["spec"]
    assert spec["policyTypes"] == ["Egress"]
    assert spec["podSelector"]["matchLabels"]["app.kubernetes.io/component"] == "docproc"
    dns, remote, local = spec["egress"]
    assert {port["port"] for port in dns["ports"]} == {53}
    assert remote["to"] == [
        {
            "podSelector": {"matchLabels": {"app": "seaweedfs"}},
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "storage"}},
        }
    ]
    assert remote["ports"] == [{"port": 9000, "protocol": "TCP"}]
    assert local["to"] == [{"podSelector": {"matchLabels": {"app": "seaweedfs-local"}}}]
    # Neither postgres, nor the release pods, nor the model-provider rule.
    assert "postgres" not in str(spec)
    assert "203.0.113.0/24" not in str(spec)
    release_wide = _named(objects, "NetworkPolicy", "rudix-allow-egress")
    assert release_wide is not None
    assert release_wide["spec"]["podSelector"]["matchExpressions"] == [
        {"key": "app.kubernetes.io/component", "operator": "NotIn", "values": ["docproc"]}
    ]
    # Without docproc the release-wide policy selects every release pod, as before.
    without = render_chart([str(override)])
    assert _named(without, "NetworkPolicy", "rudix-docproc-egress") is None
    release_wide = _named(without, "NetworkPolicy", "rudix-allow-egress")
    assert release_wide is not None
    assert "matchExpressions" not in release_wide["spec"]["podSelector"]


def test_docproc_egress_rules_and_the_missing_storage_guard_r15_07() -> None:
    restricted = {**ENABLED, "networkPolicy.egress.enabled": "true"}
    message = render_failure(set_values=restricted)
    assert "docproc with networkPolicy.egress.enabled needs a networkPolicy.dataStores" in message
    objects = render_chart(
        set_values={
            **restricted,
            "docproc.networkPolicy.egressRules[0].to[0].ipBlock.cidr": "198.51.100.10/32",
            "docproc.networkPolicy.egressRules[0].ports[0].port": "443",
        }
    )
    policy = _named(objects, "NetworkPolicy", "rudix-docproc-egress")
    assert policy is not None
    dns, storage = policy["spec"]["egress"]
    assert dns["ports"][0]["port"] == 53
    assert storage["to"] == [{"ipBlock": {"cidr": "198.51.100.10/32"}}]
    # Egress not restricted: no docproc egress policy (default-deny has no Egress type).
    assert _named(render_chart(set_values=ENABLED), "NetworkPolicy", "rudix-docproc-egress") is None


def test_image_digest_and_values_files_render() -> None:
    digest = "sha256:" + "b" * 64
    objects = render_chart(set_values={**ENABLED, "image.docproc.digest": digest})
    deployment = _named(objects, "Deployment", "rudix-docproc")
    assert deployment is not None
    assert containers(deployment)[0]["image"] == f"registry.invalid/rudix/docproc@{digest}"
    for path in all_values_files():
        assert_common_invariants(render_chart([path]))


@pytest.mark.parametrize(
    ("set_values", "message"),
    [
        ({"docproc.enabled": "true"}, "docproc.enabled needs docproc.existingSecret"),
        (
            {"docproc.enabled": "true", "docproc.existingSecret": "s"},
            "docproc.enabled needs docproc.s3.endpoint",
        ),
        (
            {
                "docproc.enabled": "true",
                "docproc.existingSecret": "s",
                "docproc.s3.endpoint": "http://m:9000",
            },
            "docproc.enabled needs docproc.s3.bucket",
        ),
        ({**ENABLED, "docproc.env.LOG_LEVEL": "debug"}, "must start with DOCPROC_"),
        (
            {**ENABLED, "docproc.env.DOCPROC_SHARED_SECRET": "literal"},
            "is a secret; put it in docproc.existingSecret",
        ),
        (
            {**ENABLED, "docproc.env.DOCPROC_S3_ACCESS_KEY": "literal"},
            "is a secret; put it in docproc.existingSecret",
        ),
        ({**ENABLED, "docproc.env.DOCPROC_S3_BUCKET": "other"}, "is set by the chart"),
        ({**ENABLED, "docproc.env.DOCPROC_LOG_FORMAT": "text"}, "is set by the chart"),
    ],
)
def test_invalid_values_fail_with_clear_messages(set_values: dict[str, str], message: str) -> None:
    assert message in render_failure(set_values=set_values)
