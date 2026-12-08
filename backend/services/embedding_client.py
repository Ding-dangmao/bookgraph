"""HTTP client for OpenAI-compatible embedding services (OmniRoute / TEI)."""

from __future__ import annotations

import logging
from typing import Any, Sequence

import httpx

from backend.core.config import get_settings

logger = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    pass


def _auth_headers() -> dict[str, str]:
    key = (get_settings().embedding_api_key or "").strip()
    if not key:
        return {}
    return {"Authorization": f"Bearer {key}"}


def embedding_health() -> bool:
    settings = get_settings()
    base = (settings.embedding_base_url or "").rstrip("/")
    if not base:
        return False
    headers = _auth_headers()
    try:
        with httpx.Client(timeout=3.0, headers=headers) as client:
            # TEI exposes /health; OmniRoute / OpenAI stacks use /v1/models
            for path in ("/health", "/api/health", "/v1/models", "/models"):
                try:
                    r = client.get(f"{base}{path}")
                    if r.status_code < 500:
                        return True
                except httpx.HTTPError:
                    continue
            # Probe embeddings with empty rejection still proves reachability
            r = client.post(
                f"{base}/v1/embeddings",
                json={"model": settings.embedding_model, "input": ["ping"]},
                timeout=5.0,
            )
            return r.status_code < 500
    except Exception as exc:  # noqa: BLE001
        logger.debug("embedding health failed: %s", exc)
        return False


def embed_texts(texts: Sequence[str]) -> list[list[float]]:
    """Embed a batch of texts. Raises EmbeddingError on failure.

    Uses model-routes ``embedding`` slot with ordered failover when configured.
    """
    from backend.services.model_router import embed_with_failover

    vectors, model_used = embed_with_failover(list(texts))
    if model_used:
        logger.debug("embedding used model=%s n=%s", model_used, len(vectors))
    return vectors


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]


__all__ = ["EmbeddingError", "embed_query", "embed_texts", "embedding_health"]
