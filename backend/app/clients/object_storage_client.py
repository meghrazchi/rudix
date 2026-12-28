from typing import Any

from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from app.clients.factory import create_object_storage_client
from app.core.config import settings
from app.core.logging import get_logger

object_storage_client: Any | None = None
logger = get_logger("clients.object_storage")


def init_object_storage() -> None:
    global object_storage_client
    object_storage_client = create_object_storage_client(settings)
    try:
        if settings.object_storage_bootstrap_bucket:
            ensure_object_storage_bucket()
        else:
            object_storage_client.head_bucket(Bucket=settings.object_storage_bucket)
        logger.info(
            "object_storage.init.success",
            endpoint=str(settings.object_storage_endpoint),
            bucket=settings.object_storage_bucket,
            bootstrap_bucket=settings.object_storage_bootstrap_bucket,
        )
    except Exception as exc:
        logger.warning(
            "object_storage.init.unavailable",
            endpoint=str(settings.object_storage_endpoint),
            bucket=settings.object_storage_bucket,
            error=exc.__class__.__name__,
            detail=str(exc),
        )
        close_object_storage()


def close_object_storage() -> None:
    global object_storage_client
    if object_storage_client is not None:
        close_method = getattr(object_storage_client, "close", None)
        if callable(close_method):
            close_method()
        object_storage_client = None
        logger.info("object_storage.close")


def get_object_storage_client(*, lazy_init: bool = True) -> Any | None:
    """Return active S3 client, optionally attempting a lazy initialization."""
    if object_storage_client is not None:
        return object_storage_client
    if not lazy_init:
        return None
    try:
        init_object_storage()
    except Exception as exc:
        logger.warning(
            "object_storage.lazy_init.failed",
            endpoint=str(settings.object_storage_endpoint),
            bucket=settings.object_storage_bucket,
            error=exc.__class__.__name__,
        )
        return None
    return object_storage_client


def check_object_storage_health() -> bool:
    if object_storage_client is None:
        return False
    try:
        object_storage_client.head_bucket(Bucket=settings.object_storage_bucket)
        return True
    except ClientError:
        return False
    except Exception:
        return False


def ensure_object_storage_bucket() -> None:
    if object_storage_client is None:
        raise RuntimeError("object storage client is not initialized")

    try:
        object_storage_client.head_bucket(Bucket=settings.object_storage_bucket)
        logger.info("object_storage.bucket.exists", bucket=settings.object_storage_bucket)
        return
    except ClientError as exc:
        error_code = str(exc.response.get("Error", {}).get("Code", ""))
        if error_code not in {"404", "NoSuchBucket", "NotFound"}:
            logger.error(
                "object_storage.bucket.ensure.failed",
                bucket=settings.object_storage_bucket,
                error_code=error_code,
                error=exc.__class__.__name__,
                exc_info=exc,
            )
            raise

    object_storage_client.create_bucket(Bucket=settings.object_storage_bucket)
    logger.info("object_storage.bucket.created", bucket=settings.object_storage_bucket)
