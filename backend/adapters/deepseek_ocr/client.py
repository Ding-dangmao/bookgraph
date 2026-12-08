"""DeepSeek document OCR adapter (formula-aware layout recognition)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from backend.core.config import get_settings


class DeepSeekOcrError(RuntimeError):
    """Raised when DeepSeek OCR fails."""


@dataclass
class DeepSeekOcrResult:
    purpose: str
    page_count: int
    pages: list[dict[str, Any]]
    raw: dict[str, Any]


class DeepSeekOcrClient:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.base_url = "https://api.deepseek.com"
        self.api_key = self.settings.deepseek_api_key

    def health(self) -> bool:
        return bool(self.api_key)

    def recognize(
        self,
        *,
        filename: str,
        data: bytes,
        purpose: str | None = None,
        content_type: str | None = None,
        timeout_sec: int | None = None,
    ) -> DeepSeekOcrResult:
        if not self.api_key:
            raise DeepSeekOcrError("DEEPSEEK_API_KEY is not configured")

        purpose = purpose or self.settings.formula_enrich_ocr_purpose
        mime = content_type or "application/pdf"
        read_timeout = float(
            timeout_sec
            if timeout_sec is not None
            else self.settings.formula_enrich_timeout_sec
        )
        timeout = httpx.Timeout(60.0, connect=30.0, write=600.0, read=read_timeout)
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    f"{self.base_url}/v1/tools/ocr",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    files={"file": (filename, data, mime)},
                    data={"purpose": purpose},
                )
        except Exception as exc:  # noqa: BLE001
            raise DeepSeekOcrError(f"OCR request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise DeepSeekOcrError(f"OCR failed: {resp.status_code} {resp.text[:800]}")
        payload = resp.json()
        pages = payload.get("pages") or []
        if not isinstance(pages, list):
            raise DeepSeekOcrError(f"unexpected OCR payload: {payload!r}"[:500])
        return DeepSeekOcrResult(
            purpose=str(payload.get("purpose") or purpose),
            page_count=int(payload.get("page_count") or len(pages)),
            pages=[p for p in pages if isinstance(p, dict)],
            raw=payload,
        )


def get_deepseek_ocr_client() -> DeepSeekOcrClient:
    return DeepSeekOcrClient()
