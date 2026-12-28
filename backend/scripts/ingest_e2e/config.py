"""Configuration and environment of the end-to-end ingestion benchmark.

No external provider is called: embeddings and the vector index are stubs whose latency is
an explicit parameter, object storage is a local directory, and the broker is kombu's
``filesystem`` transport, so real prefork worker processes exchange real messages.
PostgreSQL is real (``--database-url``), because its round trips are part of the measurement.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

CONFIG_ENV = "RUDIX_INGEST_E2E_CONFIG"
QUEUE = "documents.processing"


@dataclass(frozen=True)
class BenchConfig:
    work_dir: str
    embed_latency_ms: float = 300.0
    embed_latency_per_text_ms: float = 0.0
    qdrant_latency_ms: float = 5.0
    broker_poll_ms: float = 10.0

    @property
    def objects(self) -> Path:
        return Path(self.work_dir) / "objects"

    @property
    def broker(self) -> Path:
        return Path(self.work_dir) / "broker"

    @property
    def points(self) -> Path:
        return Path(self.work_dir) / "points"

    @property
    def events(self) -> Path:
        return Path(self.work_dir) / "events"

    def prepare(self) -> None:
        for path in (self.objects, self.broker, self.points, self.events):
            path.mkdir(parents=True, exist_ok=True)

    def dump(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_env(cls) -> BenchConfig:
        return cls(**json.loads(os.environ[CONFIG_ENV]))


def check_database_url(url: str) -> str:
    """Only a throwaway database: the run writes organizations, documents, and chunks."""
    name = urlsplit(url).path.lstrip("/")
    if "bench" not in name and "test" not in name:
        raise ValueError("the benchmark database name must contain 'bench' or 'test'")
    return url


def benchmark_env(config: BenchConfig, database_url: str) -> dict[str, str]:
    """Settings of the benchmark processes; values already exported win for tunables only."""
    return {
        CONFIG_ENV: config.dump(),
        "ENVIRONMENT": "test",
        "DATABASE_URL": check_database_url(database_url),
        "API_BASE_URL": "http://localhost:8000",
        "FRONTEND_BASE_URL": "http://localhost:3000",
        "QDRANT_URL": "http://127.0.0.1:1",
        "QDRANT_COLLECTION": "benchmark",
        "QDRANT_BOOTSTRAP_COLLECTION": "false",
        "OBJECT_STORAGE_ENDPOINT": "http://127.0.0.1:1",
        "OBJECT_STORAGE_ACCESS_KEY": "benchmark",
        "OBJECT_STORAGE_SECRET_KEY": "benchmark",
        "OBJECT_STORAGE_BUCKET": "documents",
        "RABBITMQ_URL": "amqp://guest:guest@127.0.0.1:1//",
        "REDIS_URL": "redis://127.0.0.1:1/0",
        "OPENAI_API_KEY": "sk-benchmark-not-a-key",
        "AUTH_PROVIDER": "app",
        "APP_AUTH_SECRET": "benchmark-secret",
        "WORKER_METRICS_ENABLED": "false",
        "ENTERPRISE_GRAPH_ENABLED": "false",
        "FEATURE_ENABLE_ENTITY_EXTRACTION": "false",
        "FEATURE_ENABLE_RELATION_EXTRACTION": "false",
        "OCR_DEFAULT_LANGUAGES": "eng",
        "DLP_ACTION": "warn",
        "INGEST_TEMP_DIR": config.work_dir,
    }
