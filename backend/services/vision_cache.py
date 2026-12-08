"""Vision VLM response cache in Redis (avoid re-hitting Qwen for same figure).

Authoritative result still lives in Postgres ``document_blocks.source_metadata.vision``.
This cache is only a GPU/time saver for identical content_hash + model + prompt.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from backend.core.config import get_settings
from backend.core.redis_client import get_redis

logger = logging.getLogger(__name__)

PROMPT_VERSION = "v3-object-identity"  # bump when ANNOTATE_SYSTEM / schema changes
_KEY_PREFIX = "bookgraph:vision:cache:"


def cache_key(*, content_hash: str, model: str, tier: str) -> str:
    raw = f"{content_hash}|{model}|{tier}|{PROMPT_VERSION}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:40]
    return f"{_KEY_PREFIX}{digest}"


def get_cached_vision(*, content_hash: str, model: str, tier: str) -> dict[str, Any] | None:
    settings = get_settings()
    if not settings.vision_cache_enabled:
        return None
    if not content_hash:
        return None
    try:
        raw = get_redis().get(cache_key(content_hash=content_hash, model=model, tier=tier))
        if not raw:
            return None
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("vision cache get failed: %s", exc)
        return None


def set_cached_vision(
    *,
    content_hash: str,
    model: str,
    tier: str,
    vision: dict[str, Any],
) -> None:
    settings = get_settings()
    if not settings.vision_cache_enabled or not content_hash:
        return
    try:
        ttl = max(60, int(settings.vision_cache_ttl_sec or 604800))
        get_redis().setex(
            cache_key(content_hash=content_hash, model=model, tier=tier),
            ttl,
            json.dumps(vision, ensure_ascii=False),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("vision cache set failed: %s", exc)


__all__ = [
    "PROMPT_VERSION",
    "cache_key",
    "get_cached_vision",
    "set_cached_vision",
]
