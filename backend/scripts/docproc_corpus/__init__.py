"""Synthetic document-processing corpus, builder, and golden outputs (1.5.0, R15-01).

``write_corpus`` writes the corpus files (every byte is generated here, no third-party
content), ``compute_golden`` runs the Python ingestion implementation on a file and returns
the outputs the Rust service (R15-04 to R15-06) must reproduce. See
``tests/fixtures/docproc_corpus/README.md``.

Importing the package gives the strict settings placeholders for the services the corpus
tools never contact, so the ingestion modules import outside a configured environment.
"""

from __future__ import annotations

import os

_PLACEHOLDERS = {
    "ENVIRONMENT": "test",
    "API_BASE_URL": "http://localhost:8000",
    "FRONTEND_BASE_URL": "http://localhost:3000",
    "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app",
    "QDRANT_URL": "http://localhost:6333",
    "QDRANT_COLLECTION": "documents",
    "OBJECT_STORAGE_ENDPOINT": "http://localhost:9000",
    "OBJECT_STORAGE_ACCESS_KEY": "corpus-placeholder",
    "OBJECT_STORAGE_SECRET_KEY": "corpus-placeholder",
    "OBJECT_STORAGE_BUCKET": "documents",
    "RABBITMQ_URL": "amqp://corpus:corpus@localhost:5672//",
    "REDIS_URL": "redis://localhost:6379/0",
    "OPENAI_API_KEY": "sk-corpus-placeholder",
    "AUTH_PROVIDER": "app",
    "APP_AUTH_SECRET": "corpus-placeholder",
}
for _name, _value in _PLACEHOLDERS.items():
    os.environ.setdefault(_name, _value)
