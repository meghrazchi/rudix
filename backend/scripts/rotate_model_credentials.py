"""Re-encrypt organization model credentials and webhook signing secrets under the first key in
the key ring (R11-01, R19-07).

Run after adding a new first entry to MODEL_CREDENTIAL_ENCRYPTION_KEYS (keep the old entries
until this reports ``failed=0`` and ``remaining=0``). Idempotent; reports counts only.
Runs on the maintenance session (``DATABASE_MAINTENANCE_URL``, BYPASSRLS) so it sees every
organization's rows.

Usage (inside the API container):
    python scripts/rotate_model_credentials.py --batch-size 100
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import func, or_, select

from app.db.session import maintenance_session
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


def load_webhooks() -> Any:
    return importlib.import_module("app.models.webhook").Webhook


async def run(
    args: argparse.Namespace,
    *,
    loader: Callable[[], Any | None] | None = None,
    session_factory: Callable[[], Any] = maintenance_session,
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
    model = (loader or load_model)()
    if model is None:
        out("Model credential storage is not available in this build.")
        return 2
    totals = RotationCounts()
    last_id: Any = None
    async with session_factory() as session:
        while True:
            query = select(model)
            if loader is load_webhooks:  # a webhook may have no stored secret
                query = query.where(model.encrypted_secret.is_not(None))
            query = query.order_by(model.id).limit(args.batch_size).with_for_update()
            if last_id is not None:
                query = query.where(model.id > last_id)
            rows = list((await session.execute(query)).scalars())
            if not rows:
                break
            last_id = rows[-1].id
            totals.add(rotate_rows(rows, cipher))
            await session.commit()
        count_query = (
            select(func.count())
            .select_from(model)
            .where(
                or_(
                    model.encryption_key_id.is_(None),
                    model.encryption_key_id != cipher.key_id,
                )
            )
        )
        if loader is load_webhooks:
            count_query = count_query.where(model.encrypted_secret.is_not(None))
        remaining = int((await session.execute(count_query)).scalar_one())
    out(
        f"rotated={totals.rotated} skipped={totals.skipped} failed={totals.failed} "
        f"remaining={remaining}"
    )
    if remaining == 0 and not totals.failed:
        out("All rows use the active key; older key entries can be dropped.")
    else:
        out("Keep older key entries until failed=0 and remaining=0.")
    return 1 if totals.failed or remaining else 0


async def run_all(args: argparse.Namespace) -> int:
    print("Model credentials:")
    code = await run(args)
    print("Webhook signing secrets:")
    return max(code, await run(args, loader=load_webhooks))


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run_all(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
