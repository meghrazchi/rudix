"""Re-encrypt organization model credentials under the first key in the key ring (R11-01).

Run after adding a new first entry to MODEL_CREDENTIAL_ENCRYPTION_KEYS (keep the old entries
until this reports ``failed=0`` and ``pending=0``). Idempotent; reports counts only.

Usage (inside the API container):
    python scripts/rotate_model_credentials.py --batch-size 100
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import select

from app.db.session import SessionLocal
from app.shared.crypto.credential_cipher import CredentialCipher, CredentialEncryptionError
from app.shared.crypto.rotation import RotationCounts, rotate_rows

MODEL_PATH = "app.models.provider_credential"
MODEL_NAME = "OrgProviderCredential"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Re-encrypt model credentials under the new key.")
    parser.add_argument("--batch-size", type=int, default=100, help="Rows per transaction")
    return parser.parse_args(argv)


def load_model() -> Any | None:
    try:
        module = importlib.import_module(MODEL_PATH)
    except ModuleNotFoundError:
        return None
    return getattr(module, MODEL_NAME)


async def run(
    args: argparse.Namespace,
    *,
    session_factory: Callable[[], Any] = SessionLocal,
    out: Callable[[str], None] = print,
) -> int:
    if args.batch_size < 1:
        out("--batch-size must be at least 1.")
        return 2
    try:
        cipher = CredentialCipher.for_model_credentials()
    except CredentialEncryptionError:
        out("MODEL_CREDENTIAL_ENCRYPTION_KEYS is empty or invalid.")
        return 2
    model = load_model()
    if model is None:
        out("Model credential storage is not available in this build.")
        return 2
    totals = RotationCounts()
    last_id: Any = None
    async with session_factory() as session:
        while True:
            query = select(model).order_by(model.id).limit(args.batch_size)
            if last_id is not None:
                query = query.where(model.id > last_id)
            rows = list((await session.execute(query)).scalars())
            if not rows:
                break
            last_id = rows[-1].id
            totals.add(rotate_rows(rows, cipher))
            await session.commit()
    out(f"rotated={totals.rotated} skipped={totals.skipped} failed={totals.failed}")
    return 1 if totals.failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
