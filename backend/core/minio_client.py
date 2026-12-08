"""MinIO client helpers."""

from __future__ import annotations

from io import BytesIO
from typing import BinaryIO

from minio import Minio
from minio.error import S3Error
from urllib3 import BaseHTTPResponse

from backend.core.config import get_settings

_client: Minio | None = None


def get_minio() -> Minio:
    global _client
    if _client is None:
        settings = get_settings()
        _client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
    return _client


def ensure_bucket() -> None:
    settings = get_settings()
    client = get_minio()
    if not client.bucket_exists(settings.minio_bucket):
        client.make_bucket(settings.minio_bucket)


def check_minio() -> bool:
    try:
        client = get_minio()
        client.list_buckets()
        return True
    except Exception:
        return False


def object_exists(object_key: str) -> bool:
    settings = get_settings()
    client = get_minio()
    try:
        client.stat_object(settings.minio_bucket, object_key)
        return True
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject", "NotFound"}:
            return False
        raise


def upload_fileobj(
    object_key: str,
    stream: BinaryIO,
    size: int,
    content_type: str | None = None,
) -> str:
    settings = get_settings()
    client = get_minio()
    ensure_bucket()
    client.put_object(
        settings.minio_bucket,
        object_key,
        stream,
        length=size,
        content_type=content_type or "application/octet-stream",
    )
    return object_key


def put_bytes(
    object_key: str,
    data: bytes,
    content_type: str | None = None,
) -> str:
    return upload_fileobj(
        object_key,
        BytesIO(data),
        len(data),
        content_type=content_type,
    )


def remove_object(object_key: str) -> None:
    settings = get_settings()
    client = get_minio()
    try:
        client.remove_object(settings.minio_bucket, object_key)
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject", "NotFound"}:
            return
        raise


def get_object(object_key: str) -> BaseHTTPResponse:
    settings = get_settings()
    client = get_minio()
    return client.get_object(settings.minio_bucket, object_key)