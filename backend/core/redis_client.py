"""Redis connectivity helpers."""

from __future__ import annotations

import redis

from backend.core.config import get_settings

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        settings = get_settings()
        _client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _client


def check_redis() -> bool:
    try:
        return bool(get_redis().ping())
    except Exception:
        return False