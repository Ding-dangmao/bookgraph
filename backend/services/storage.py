"""File validation, hashing, and MinIO storage helpers."""

from __future__ import annotations

import hashlib
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from backend.core.config import get_settings
from backend.core import minio_client

ALLOWED_EXTENSIONS = {".pdf", ".epub"}
ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/epub+zip",
    "application/zip",
    "application/octet-stream",
}


class StorageValidationError(ValueError):
    """Raised when an uploaded file fails validation."""


@dataclass
class StoredUpload:
    sha256: str
    size_bytes: int
    filename: str
    content_type: str
    storage_path: str
    temp_path: Path
    uploaded_new_object: bool = False


def sanitize_filename(filename: str) -> str:
    name = Path(filename or "upload.bin").name
    name = re.sub(r"[^\w.\-()\u4e00-\u9fff]+", "_", name, flags=re.UNICODE)
    name = name.strip("._") or "upload.bin"
    return name[:200]


def build_object_key(sha256: str, filename: str) -> str:
    safe = sanitize_filename(filename)
    return f"originals/{sha256[:2]}/{sha256}/{safe}"


def _detect_kind(header: bytes, extension: str) -> str:
    ext = extension.lower()
    if header.startswith(b"%PDF") or ext == ".pdf":
        if not header.startswith(b"%PDF") and ext == ".pdf":
            raise StorageValidationError("PDF 文件魔数校验失败")
        return "pdf"
    if header.startswith(b"PK") or ext == ".epub":
        if not header.startswith(b"PK") and ext == ".epub":
            raise StorageValidationError("EPUB 文件魔数校验失败（应为 ZIP 容器）")
        return "epub"
    raise StorageValidationError("仅支持 PDF / EPUB 文件")


def prepare_upload(
    *,
    filename: str,
    content_type: str | None,
    data: bytes,
) -> StoredUpload:
    settings = get_settings()
    safe_name = sanitize_filename(filename)
    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise StorageValidationError("仅支持 .pdf / .epub 扩展名")

    size = len(data)
    if size <= 0:
        raise StorageValidationError("空文件不允许上传")
    # upload_max_mb <= 0 means no size limit
    max_mb = int(settings.upload_max_mb or 0)
    if max_mb > 0 and size > max_mb * 1024 * 1024:
        raise StorageValidationError(f"文件超过大小限制（{max_mb}MB）")

    ctype = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if ctype not in ALLOWED_CONTENT_TYPES:
        raise StorageValidationError(f"不支持的 Content-Type: {ctype}")

    header = data[:8]
    kind = _detect_kind(header, extension)
    if kind == "pdf":
        ctype = "application/pdf"
    elif kind == "epub":
        ctype = "application/epub+zip"

    sha256 = hashlib.sha256(data).hexdigest()
    object_key = build_object_key(sha256, safe_name)

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=extension)
    tmp_path = Path(tmp.name)
    try:
        tmp.write(data)
        tmp.flush()
        tmp.close()
    except Exception:
        tmp.close()
        tmp_path.unlink(missing_ok=True)
        raise

    return StoredUpload(
        sha256=sha256,
        size_bytes=size,
        filename=safe_name,
        content_type=ctype,
        storage_path=object_key,
        temp_path=tmp_path,
    )


def ensure_object_uploaded(upload: StoredUpload) -> StoredUpload:
    if minio_client.object_exists(upload.storage_path):
        upload.uploaded_new_object = False
        return upload
    with upload.temp_path.open("rb") as fh:
        minio_client.upload_fileobj(
            upload.storage_path,
            fh,
            upload.size_bytes,
            upload.content_type,
        )
    upload.uploaded_new_object = True
    return upload


def cleanup_temp(upload: StoredUpload | None) -> None:
    if upload is None:
        return
    upload.temp_path.unlink(missing_ok=True)


def rollback_object(upload: StoredUpload | None) -> None:
    if upload is None or not upload.uploaded_new_object:
        return
    try:
        minio_client.remove_object(upload.storage_path)
    except Exception:
        pass
