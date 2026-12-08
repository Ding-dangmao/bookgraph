"""Infinity document-engine client (hybrid full-text + dense vector).

Aligned with RAGFlow's Infinity backend (v0.7.5): match_text + match_dense +
weighted_sum fusion. PG embedding_chunks remains the source of truth / fallback.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from backend.core.config import get_settings

logger = logging.getLogger(__name__)

_lock = threading.RLock()
_conn: Any = None
_table_ready = False


class InfinityError(RuntimeError):
    pass


def _connect():
    import infinity
    from infinity.common import NetworkAddress

    settings = get_settings()
    return infinity.connect(NetworkAddress(settings.infinity_host, int(settings.infinity_port)))


def disconnect() -> None:
    global _conn, _table_ready
    with _lock:
        if _conn is not None:
            try:
                _conn.disconnect()
            except Exception:
                pass
            _conn = None
            _table_ready = False


def get_connection():
    """Return a process-local Infinity connection (reconnect on failure)."""
    global _conn
    with _lock:
        if _conn is not None:
            return _conn
        _conn = _connect()
        return _conn


def infinity_enabled() -> bool:
    return bool(get_settings().infinity_enabled)


def infinity_health() -> bool:
    """Cheap HTTP/admin probe via table list; False when disabled or down."""
    if not infinity_enabled():
        return False
    try:
        settings = get_settings()
        conn = get_connection()
        db = conn.get_database(settings.infinity_db)
        db.list_tables()
        return True
    except Exception as exc:
        logger.debug("infinity_health failed: %s", exc)
        disconnect()
        return False


def ensure_table():
    """Create database table + full-text index if missing."""
    global _table_ready
    if _table_ready:
        return get_table()

    import infinity
    from infinity.common import ConflictType
    from infinity.index import IndexInfo, IndexType

    settings = get_settings()
    dim = int(settings.embedding_dim)
    with _lock:
        if _table_ready:
            return get_table()
        conn = get_connection()
        db = conn.get_database(settings.infinity_db)
        table_name = settings.infinity_table
        existing = []
        try:
            res = db.list_tables()
            # SDK may return object with table_names or a list
            if hasattr(res, "table_names"):
                existing = list(res.table_names or [])
            elif isinstance(res, (list, tuple)):
                existing = list(res)
        except Exception:
            existing = []

        if table_name not in existing:
            db.create_table(
                table_name,
                {
                    "chunk_id": {"type": "varchar", "constraints": ["primary key"]},
                    "source_type": {"type": "varchar", "default": ""},
                    "source_id": {"type": "varchar", "default": ""},
                    "book_id": {"type": "varchar", "default": ""},
                    "entity_id": {"type": "varchar", "default": ""},
                    "content": {"type": "varchar", "default": ""},
                    "embedding": {"type": f"vector,{dim},float"},
                },
                ConflictType.Ignore,
            )
            table = db.get_table(table_name)
            # Prefer Chinese analyzer when available; fall back to default FullText.
            try:
                table.create_index(
                    "idx_content_ft",
                    IndexInfo(
                        "content",
                        IndexType.FullText,
                        {"ANALYZER": "chinese"},
                    ),
                    ConflictType.Ignore,
                )
            except Exception:
                try:
                    table.create_index(
                        "idx_content_ft",
                        IndexInfo("content", IndexType.FullText),
                        ConflictType.Ignore,
                    )
                except Exception as exc:
                    logger.warning("Infinity FullText index create skipped: %s", exc)
        _table_ready = True
        return db.get_table(table_name)


def get_table():
    settings = get_settings()
    conn = get_connection()
    return conn.get_database(settings.infinity_db).get_table(settings.infinity_table)


__all__ = [
    "InfinityError",
    "disconnect",
    "ensure_table",
    "get_connection",
    "get_table",
    "infinity_enabled",
    "infinity_health",
]
