"""Helm chart: KEDA autoscaling of docproc (1.5.0, R15-08)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.helm_support import (
    CHART_DIR,
    assert_common_invariants,
    render_chart,
    render_failure,
    values_file,
)

CI_VALUES = values_file("ci/all-features-values.yaml")
HPA_VALUES = values_file("ci/hpa-values.yaml")
_RUST_METRICS = (
    Path(__file__).resolve().parents[2]
    / "services"
    / "docproc"
    / "crates"
    / "telemetry"
    / "src"
    / "lib.rs"
)


def _named(objects: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    return next(
        (o for o in objects if o["kind"] == kind and o["metadata"]["name"] == name),
        None,
    )


def _triggers(scaled: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t.get("name") or t["type"]: t for t in scaled["spec"]["triggers"]}


def test_scaled_object_scales_on_queued_jobs_and_cpu() -> None:
    objects = render_chart([CI_VALUES])
    assert_common_invariants(objects)
    scaled = _named(objects, "ScaledObject", "rudix-docproc")
    assert scaled is not None
    assert scaled["apiVersion"] == "keda.sh/v1alpha1"
    assert scaled["spec"]["scaleTargetRef"]["name"] == "rudix-docproc"
    # Never below two replicas: one pod restart must not stop the rust engines.
    assert scaled["spec"]["minReplicaCount"] == 2
    assert scaled["spec"]["maxReplicaCount"] == 6
    behavior = scaled["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]
    assert behavior["scaleDown"]["stabilizationWindowSeconds"] >= 60
    triggers = _triggers(scaled)
    queued = triggers["queued-jobs"]
    assert queued["type"] == "prometheus"
    assert queued["metricType"] == "AverageValue"
    assert queued["metadata"]["query"] == (
        'sum(rudix_docproc_jobs_queued{namespace="rudix"}) or vector(0)'
    )
    assert queued["metadata"]["threshold"] == "2"
    assert queued["metadata"]["serverAddress"].endswith(".invalid:9090")
    assert triggers["cpu"] == {
        "type": "cpu",
        "metricType": "Utilization",
        "metadata": {"value": "70"},
    }


def test_the_queried_series_is_exported_by_the_service() -> None:
    scaled = _named(render_chart([CI_VALUES]), "ScaledObject", "rudix-docproc")
    assert scaled is not None
    query = _triggers(scaled)["queued-jobs"]["metadata"]["query"]
    (series,) = set(re.findall(r"rudix_[a-z_]+", query))
    assert f'"{series}"' in _RUST_METRICS.read_text()


def test_keda_owns_the_replica_count() -> None:
    deployment = _named(render_chart([CI_VALUES]), "Deployment", "rudix-docproc")
    assert deployment is not None
    assert "replicas" not in deployment["spec"]


def test_no_docproc_objects_in_hpa_values_by_default() -> None:
    objects = render_chart([HPA_VALUES])
    assert _named(objects, "ScaledObject", "rudix-docproc") is None
    assert _named(objects, "HorizontalPodAutoscaler", "rudix-docproc") is None


def test_hpa_mode_keeps_fixed_replicas_and_adds_no_autoscaler(tmp_path: Path) -> None:
    override = tmp_path / "hpa-docproc.yaml"
    override.write_text(
        "docproc:\n"
        "  enabled: true\n"
        "  existingSecret: docproc-secret\n"
        "  s3:\n"
        "    endpoint: http://seaweedfs.storage.svc:9000\n"
        "    bucket: documents\n"
    )
    objects = render_chart([HPA_VALUES, str(override)])
    deployment = _named(objects, "Deployment", "rudix-docproc")
    assert deployment is not None
    assert deployment["spec"]["replicas"] == 2
    assert _named(objects, "ScaledObject", "rudix-docproc") is None
    assert _named(objects, "HorizontalPodAutoscaler", "rudix-docproc") is None


def test_autoscaling_off_keeps_fixed_replicas(tmp_path: Path) -> None:
    override = tmp_path / "fixed.yaml"
    override.write_text("autoscaling:\n  enabled: false\n")
    objects = render_chart([CI_VALUES, str(override)])
    deployment = _named(objects, "Deployment", "rudix-docproc")
    assert deployment is not None
    assert deployment["spec"]["replicas"] == 2
    assert _named(objects, "ScaledObject", "rudix-docproc") is None


def test_docproc_off_renders_no_scaled_object(tmp_path: Path) -> None:
    override = tmp_path / "off.yaml"
    override.write_text("docproc:\n  enabled: false\n")
    objects = render_chart([CI_VALUES, str(override)])
    assert not [o for o in objects if "docproc" in o["metadata"]["name"]]


def test_targets_are_configurable(tmp_path: Path) -> None:
    override = tmp_path / "targets.yaml"
    override.write_text(
        "autoscaling:\n"
        "  docproc:\n"
        "    minReplicas: 3\n"
        "    maxReplicas: 9\n"
        "    targetQueuedJobs: 5\n"
        "    targetCPUUtilizationPercentage: 55\n"
        "  prometheus:\n"
        '    labelMatchers: job="rudix-docproc"\n'
    )
    scaled = _named(render_chart([CI_VALUES, str(override)]), "ScaledObject", "rudix-docproc")
    assert scaled is not None
    assert (scaled["spec"]["minReplicaCount"], scaled["spec"]["maxReplicaCount"]) == (3, 9)
    triggers = _triggers(scaled)
    assert triggers["queued-jobs"]["metadata"]["threshold"] == "5"
    assert 'job="rudix-docproc"' in triggers["queued-jobs"]["metadata"]["query"]
    assert triggers["cpu"]["metadata"]["value"] == "55"


def test_values_define_the_docproc_autoscaling_block() -> None:
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text())
    block = values["autoscaling"]["docproc"]
    assert block["minReplicas"] >= 2
    assert block["maxReplicas"] >= block["minReplicas"]


@pytest.mark.parametrize("file", ["values-staging.yaml", "values-production.yaml"])
def test_environment_files_leave_docproc_off(file: str) -> None:
    objects = render_chart([values_file(file)])
    assert _named(objects, "ScaledObject", "rudix-docproc") is None


def test_missing_server_address_still_fails_with_docproc_on(tmp_path: Path) -> None:
    override = tmp_path / "keda.yaml"
    override.write_text(
        "autoscaling:\n  enabled: true\n  mode: keda\n"
        "docproc:\n  enabled: true\n  existingSecret: s\n"
        "  s3:\n    endpoint: http://seaweedfs:9000\n    bucket: b\n"
    )
    assert "autoscaling.prometheus.serverAddress is required" in render_failure([str(override)])
