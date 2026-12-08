"""HTTP client for host DocLayout-YOLO extract service."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.core.config import get_settings

logger = logging.getLogger(__name__)


class DocLayoutError(RuntimeError):
    pass


def doclayout_health() -> bool:
    settings = get_settings()
    if not settings.doclayout_enabled:
        return False
    url = settings.doclayout_base_url.rstrip("/") + "/health"
    try:
        with httpx.Client(timeout=5.0) as client:
            res = client.get(url)
        return res.status_code < 500
    except Exception:  # noqa: BLE001
        return False


def extract_figures_from_pdf(
    pdf_bytes: bytes,
    *,
    filename: str = "book.pdf",
    book_id: str = "",
    book_title: str = "",
    start_page: int = 1,
    end_page: int = 0,
    ocr: bool | None = None,
) -> dict[str, Any]:
    """Call host DocLayout service; returns {ok, items[{..., image_b64}]}."""
    settings = get_settings()
    if not settings.doclayout_enabled:
        raise DocLayoutError("doclayout disabled (DOCLAYOUT_ENABLED=false)")
    url = settings.doclayout_base_url.rstrip("/") + "/v1/extract"
    # Captions: PDF text layer only. Scanned figure names → parse-stage OCR.
    _ = ocr  # API compat; always false
    use_ocr = False
    timeout = httpx.Timeout(
        settings.doclayout_timeout_sec,
        connect=15.0,
        write=120.0,
        read=settings.doclayout_timeout_sec,
    )
    data = {
        "start_page": str(start_page),
        "end_page": str(end_page),
        "dpi": str(settings.doclayout_dpi),
        "conf": str(settings.doclayout_conf),
        "ocr": "false",
        "book_id": book_id,
        "book_title": book_title,
    }
    files = {"file": (filename or "book.pdf", pdf_bytes, "application/pdf")}
    try:
        with httpx.Client(timeout=timeout) as client:
            res = client.post(url, data=data, files=files)
    except Exception as exc:  # noqa: BLE001
        raise DocLayoutError(f"doclayout request failed: {exc}") from exc
    if res.status_code >= 400:
        raise DocLayoutError(f"doclayout HTTP {res.status_code}: {res.text[:800]}")
    body = res.json()
    if not isinstance(body, dict) or not body.get("ok"):
        raise DocLayoutError(f"doclayout failed: {body!r}"[:500])
    return body


__all__ = ["DocLayoutError", "doclayout_health", "extract_figures_from_pdf"]
