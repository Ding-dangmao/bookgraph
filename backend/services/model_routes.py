"""Runtime model orchestration: ordered model lists per slot with env fallbacks."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.redis_client import get_redis

logger = logging.getLogger(__name__)

SETTINGS_KEY = "model_routes"
REDIS_KEY = "bookgraph:model_routes"
REDIS_TTL_SEC = 300

SlotKind = Literal["chat", "embedding", "vision"]

SLOT_DEFS: list[dict[str, Any]] = [
    {
        "id": "summary",
        "label": "摘要（章节 / 段落 / 实体 / 书目总览）",
        "kind": "chat",
        "description": "section/chapter/entity/overview 摘要",
    },
    {
        "id": "graph_entities",
        "label": "知识图谱 · 实体抽取",
        "kind": "chat",
        "description": "第一步：从教材正文抽取实体（默认 subq）",
    },
    {
        "id": "graph_relations",
        "label": "知识图谱 · 关系抽取",
        "kind": "chat",
        "description": "第二步：长文结构化抽边；仅用对话/推理类模型（排除 coding/cheap/flash）",
    },
    {
        "id": "graph_enrich",
        "label": "实体知识 enrichment",
        "kind": "chat",
        "description": "实体 → 知识单元 / 前置依赖；仅用对话/推理类模型（排除 coding/cheap/flash）",
    },
    {
        "id": "explore_compose",
        "label": "知识探索润色",
        "kind": "chat",
        "description": "Explore 答案合成与插图引用",
    },
    {
        "id": "toc_structure",
        "label": "目录结构化",
        "kind": "chat",
        "description": "OCR 目录文本 → 章节树",
    },
    {
        "id": "embedding",
        "label": "向量嵌入",
        "kind": "embedding",
        "description": "混合检索 / 索引；维度须匹配 EMBEDDING_DIM",
    },
    {
        "id": "vision_batch",
        "label": "Vision 批量",
        "kind": "vision",
        "description": "普通插图批注（默认 Ollama batch）",
    },
    {
        "id": "vision_complex",
        "label": "Vision 复杂图",
        "kind": "vision",
        "description": "复杂插图批注（默认 Ollama complex）",
    },
]

_cache_lock = threading.Lock()
_cache: dict[str, Any] | None = None
_cache_loaded_at = 0.0


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _local_deepseek_id() -> str:
    """Always last-resort via DEEPSEEK_API_KEY (LiteLLM), not OmniRoute."""
    s = get_settings()
    bare = (s.docling_graph_model or "deepseek-v4-flash").strip()
    if "/" in bare:
        bare = bare.split("/", 1)[-1]
    return f"local/{bare or 'deepseek-v4-flash'}"


def recommended_free_first() -> dict[str, list[str]]:
    """OmniRoute free/cheap first; local DeepSeek API key as final fallback.

    Chains are long and **staggered** across slots so concurrent pipelines do not
    all hammer the same free endpoint. Vision stays on local Ollama. Embedding
    stays on the configured dim-matched model (do not mix github 1536-d).
    """
    s = get_settings()
    local = _local_deepseek_id()

    # Shared free pools (re-ordered per slot for load spreading)
    flash_free = [
        "workbuddy/hy4flash-free",
        "codebuddy-cn/hy4flash-free",
        "cbcn/hy4flash-free",
        "agnes/agnes-3.0-flash",
        "agnes/agnes-2.5-flash",
    ]
    github_free = [
        "github/gpt-4o-mini",
        "gh/gpt-4o-mini",
        "github/gpt-4o",
    ]
    auto_budget = [
        "auto/cheap",
        "auto/coding:cheap",
        "auto/thrifty",
        "auto/coding:free",
        "auto/best-free",
        "auto/fast",
        "auto/chat",
        "auto/offline",
    ]
    auto_quality = [
        "auto/best-free",
        "auto/smart",
        "auto/best-chat",
        "auto/coding:free",
        "auto/deepseek",
        "auto/glm",
        "auto/minimax",
        "auto/gpt",
        "auto/best-fast",
        "auto/pro-chat",
        "auto/coding:fast",
        "auto/best-coding-fast",
    ]
    # Graph LLM slots (relations / enrich): chat & reasoning only.
    # Exclude coding:/cheap/thrifty/flash — they timeout, 429, or under-produce structure.
    auto_graph_chat = [
        "auto/deepseek",
        "auto/glm",
        "auto/smart",
        "auto/best-chat",
        "auto/gpt",
        "auto/reasoning",
        "auto/best-reasoning",
        "auto/pro-chat",
        "auto/kimi",
        "auto/minimax",
    ]
    # Relations: advanced models only. Weak mid-tier routes (auto/smart etc.) once
    # returned 13 edges for a 229-entity book; keep just the strong long-context set.
    auto_graph_advanced = [
        "subq/subq-savant-latest",
        "subq/subq-savant-1.4",
        "auto/deepseek",
        "auto/best-reasoning",
        "auto/reasoning",
        "auto/gpt",
        "auto/best-chat",
        "auto/pro-chat",
        "auto/kimi",
    ]

    def chain(*parts: list[str], tail: str = local) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for part in parts:
            for mid in part:
                if mid and mid not in seen:
                    seen.add(mid)
                    out.append(mid)
        if tail and tail not in seen:
            out.append(tail)
        return out

    return {
        # High-QPS short JSON: flash-free + budget autos, stagger away from graph
        "summary": chain(
            flash_free,
            ["auto/cheap", "auto/coding:cheap", "auto/thrifty", "auto/fast", "auto/chat"],
            github_free,
            ["auto/offline", "auto/best-free", "auto/minimax", "auto/glm"],
        ),
        # Step 1 entities: long-context Subq first, then local DeepSeek
        "graph_entities": chain(
            ["subq/subq-savant-latest", "subq/subq-savant-1.4"],
        ),
        # Step 2 relations: advanced models only (weak mid-tier under-produces edges)
        "graph_relations": chain(
            auto_graph_advanced,
            ["github/gpt-4o", "gh/gpt-4o"],
        ),
        # Enrich: same quality chat pool (stagger start ≠ relations head); no coding/flash
        "graph_enrich": chain(
            auto_graph_chat[1:] + auto_graph_chat[:1],
            ["github/gpt-4o-mini", "gh/gpt-4o-mini", "github/gpt-4o", "gh/gpt-4o"],
        ),
        # User-facing prose: better free chat / github then budget
        "explore_compose": chain(
            auto_quality,
            github_free,
            flash_free,
            ["auto/cheap", "auto/thrifty", "auto/offline", "auto/kimi", "auto/mimo"],
        ),
        # TOC JSON: fast free flash + cheap autos
        "toc_structure": chain(
            flash_free[::-1],
            ["auto/fast", "auto/cheap", "auto/coding:cheap", "auto/chat", "auto/thrifty"],
            github_free,
            ["auto/best-free", "auto/glm", "auto/offline", "auto/gpt"],
        ),
        # Must keep dim == EMBEDDING_DIM
        "embedding": [(s.embedding_model or "").strip() or "qwen0.6B/Qwen/Qwen3-Embedding-0.6B"],
        "vision_batch": [(s.vision_batch_model or "").strip() or "qwen3.5:9b"],
        "vision_complex": [(s.vision_complex_model or "").strip() or "qwen3.5:27b"],
    }


def _env_defaults() -> dict[str, list[str]]:
    # Runtime empty-slot fallback = free-first preset (not only bare DeepSeek).
    return recommended_free_first()


def empty_config() -> dict[str, Any]:
    defaults = _env_defaults()
    slots: dict[str, Any] = {}
    for meta in SLOT_DEFS:
        sid = meta["id"]
        slots[sid] = {
            "models": defaults.get(sid) or [],
            "enabled": True,
        }
    return {"slots": slots, "updated_at": None, "source": "env_defaults"}


def _normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = empty_config()
    if not isinstance(raw, dict):
        return base
    incoming = raw.get("slots") if isinstance(raw.get("slots"), dict) else raw
    if not isinstance(incoming, dict):
        return base
    for meta in SLOT_DEFS:
        sid = meta["id"]
        item = incoming.get(sid) or {}
        if isinstance(item, list):
            models = item
            enabled = True
        elif isinstance(item, dict):
            models = item.get("models") or []
            enabled = bool(item.get("enabled", True))
        else:
            continue
        cleaned = [str(m).strip() for m in models if str(m).strip()]
        if cleaned:
            base["slots"][sid] = {"models": cleaned, "enabled": enabled}
    # Legacy single-slot graph_extract → seed relations (entities keep Subq default)
    legacy = incoming.get("graph_extract")
    if legacy is not None:
        if isinstance(legacy, list):
            legacy_models = legacy
            legacy_enabled = True
        elif isinstance(legacy, dict):
            legacy_models = legacy.get("models") or []
            legacy_enabled = bool(legacy.get("enabled", True))
        else:
            legacy_models = []
            legacy_enabled = True
        cleaned_legacy = [str(m).strip() for m in legacy_models if str(m).strip()]
        rel_slot = base["slots"].get("graph_relations") or {}
        if cleaned_legacy and not (rel_slot.get("models") or []):
            base["slots"]["graph_relations"] = {
                "models": cleaned_legacy,
                "enabled": legacy_enabled,
            }
    if raw.get("updated_at"):
        base["updated_at"] = raw["updated_at"]
    base["source"] = raw.get("source") or "stored"
    return base


def _ensure_table(session: Session) -> None:
    session.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
              key TEXT PRIMARY KEY,
              value JSONB NOT NULL DEFAULT '{}'::jsonb,
              updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )
    )


def _read_db(db: Session | None = None) -> dict[str, Any] | None:
    own = db is None
    session = db or SessionLocal()
    try:
        _ensure_table(session)
        session.commit()
        row = session.execute(
            text("SELECT value FROM app_settings WHERE key = :k"),
            {"k": SETTINGS_KEY},
        ).fetchone()
        if not row:
            return None
        value = row[0]
        if isinstance(value, str):
            return json.loads(value)
        if isinstance(value, dict):
            return value
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("read model_routes from db failed: %s", exc)
        try:
            session.rollback()
        except Exception:
            pass
        return None
    finally:
        if own:
            session.close()


def _write_db(cfg: dict[str, Any], db: Session | None = None) -> None:
    own = db is None
    session = db or SessionLocal()
    payload = json.dumps(cfg, ensure_ascii=False)
    try:
        _ensure_table(session)
        session.execute(
            text(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (:k, CAST(:v AS jsonb), NOW())
                ON CONFLICT (key) DO UPDATE
                  SET value = EXCLUDED.value,
                      updated_at = NOW()
                """
            ),
            {"k": SETTINGS_KEY, "v": payload},
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def _read_redis() -> dict[str, Any] | None:
    try:
        raw = get_redis().get(REDIS_KEY)
        if not raw:
            return None
        return json.loads(raw)
    except Exception:
        return None


def _write_redis(cfg: dict[str, Any]) -> None:
    try:
        get_redis().setex(REDIS_KEY, REDIS_TTL_SEC, json.dumps(cfg, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        logger.debug("redis cache model_routes failed: %s", exc)


def invalidate_model_routes_cache() -> None:
    global _cache, _cache_loaded_at
    with _cache_lock:
        _cache = None
        _cache_loaded_at = 0.0
    try:
        get_redis().delete(REDIS_KEY)
    except Exception:
        pass


def get_model_routes(*, force: bool = False) -> dict[str, Any]:
    global _cache, _cache_loaded_at
    import time

    now = time.time()
    with _cache_lock:
        if not force and _cache is not None and now - _cache_loaded_at < 5:
            return json.loads(json.dumps(_cache))

    cached = None if force else _read_redis()
    if cached:
        cfg = _normalize_config(cached)
        with _cache_lock:
            _cache = cfg
            _cache_loaded_at = now
        return json.loads(json.dumps(cfg))

    db_cfg = _read_db()
    cfg = _normalize_config(db_cfg) if db_cfg else empty_config()
    if db_cfg is None:
        cfg["source"] = "env_defaults"
    else:
        cfg["source"] = "database"
    _write_redis(cfg)
    with _cache_lock:
        _cache = cfg
        _cache_loaded_at = now
    return json.loads(json.dumps(cfg))


def save_model_routes(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = _normalize_config(payload)
    cfg["updated_at"] = _utcnow()
    cfg["source"] = "database"
    # Drop empty model lists → keep env default on read via normalize? Prefer store empty
    # as explicit "use env" — store as provided after normalize (empty falls back in resolve).
    _write_db(cfg)
    invalidate_model_routes_cache()
    _write_redis(cfg)
    with _cache_lock:
        global _cache, _cache_loaded_at
        import time

        _cache = cfg
        _cache_loaded_at = time.time()
    return cfg


def resolve_model_chain(slot: str) -> list[str]:
    """Ordered models for a slot. Empty stored list → env default."""
    # Backward compat for old callers / health checks.
    if slot == "graph_extract":
        return resolve_model_chain("graph_entities") or resolve_model_chain("graph_relations")
    meta = next((s for s in SLOT_DEFS if s["id"] == slot), None)
    if not meta:
        raise KeyError(f"unknown model slot: {slot}")
    cfg = get_model_routes()
    item = (cfg.get("slots") or {}).get(slot) or {}
    if item.get("enabled") is False:
        return []
    models = [m for m in (item.get("models") or []) if m]
    if models:
        return models
    return _env_defaults().get(slot) or []


def describe_slots() -> list[dict[str, Any]]:
    cfg = get_model_routes()
    out: list[dict[str, Any]] = []
    for meta in SLOT_DEFS:
        sid = meta["id"]
        item = (cfg.get("slots") or {}).get(sid) or {}
        out.append(
            {
                **meta,
                "models": list(item.get("models") or []),
                "enabled": bool(item.get("enabled", True)),
                "effective_models": resolve_model_chain(sid),
            }
        )
    return out


def reset_model_routes() -> dict[str, Any]:
    """Clear stored overrides; runtime falls back to env defaults."""
    cleared = {
        "slots": {m["id"]: {"models": [], "enabled": True} for m in SLOT_DEFS},
        "updated_at": None,
        "source": "env_defaults",
    }
    try:
        _write_db(cleared)
    except Exception as exc:  # noqa: BLE001
        logger.warning("reset model_routes db write failed: %s", exc)
    invalidate_model_routes_cache()
    return get_model_routes(force=True)


def apply_recommended_routes() -> dict[str, Any]:
    """Persist free-first OmniRoute chains + local DeepSeek fallback."""
    preset = recommended_free_first()
    payload = {
        "slots": {
            sid: {"models": list(models), "enabled": True}
            for sid, models in preset.items()
        }
    }
    return save_model_routes(payload)


__all__ = [
    "SLOT_DEFS",
    "apply_recommended_routes",
    "describe_slots",
    "empty_config",
    "get_model_routes",
    "invalidate_model_routes_cache",
    "recommended_free_first",
    "reset_model_routes",
    "resolve_model_chain",
    "save_model_routes",
]
