"""Dual-write / hybrid search against Infinity for embedding_chunks."""

from __future__ import annotations

import logging
import math
from typing import Any
from uuid import UUID

from backend.core.config import get_settings
from backend.core.infinity_client import (
    InfinityError,
    ensure_table,
    infinity_enabled,
    infinity_health,
)

logger = logging.getLogger(__name__)

_BATCH = 256


def _escape_literal(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace("'", "''")


def clear_book_infinity(book_id: UUID | str) -> int:
    """Delete all Infinity rows for a book. Returns approximate deleted hint (0 on soft fail)."""
    if not infinity_enabled():
        return 0
    try:
        table = ensure_table()
        bid = _escape_literal(str(book_id))
        table.delete(f"book_id = '{bid}'")
        return 1
    except Exception as exc:
        logger.warning("Infinity clear_book failed (non-fatal): %s", exc)
        return 0


def upsert_infinity_rows(rows: list[dict[str, Any]]) -> int:
    """Insert chunk rows into Infinity. Caller should delete stale keys first if needed.

    Each row: chunk_id, source_type, source_id, book_id, entity_id, content, embedding(list[float]).
    Failures are logged and do not raise (PG remains source of truth).
    """
    if not rows or not infinity_enabled():
        return 0
    try:
        table = ensure_table()
    except Exception as exc:
        logger.warning("Infinity ensure_table failed (non-fatal): %s", exc)
        return 0

    # Delete existing chunk_ids then insert (Infinity has no upsert).
    n = 0
    try:
        for i in range(0, len(rows), _BATCH):
            batch = rows[i : i + _BATCH]
            ids = [str(r["chunk_id"]) for r in batch if r.get("chunk_id")]
            if ids:
                # chunked OR delete — Infinity filter supports IN-style via or
                # Prefer per-id delete for correctness when batch is large.
                for cid in ids:
                    try:
                        table.delete(f"chunk_id = '{_escape_literal(cid)}'")
                    except Exception:
                        pass
            payload = []
            for r in batch:
                emb = r.get("embedding") or []
                if not emb:
                    continue
                payload.append(
                    {
                        "chunk_id": str(r["chunk_id"]),
                        "source_type": str(r.get("source_type") or ""),
                        "source_id": str(r.get("source_id") or ""),
                        "book_id": str(r.get("book_id") or ""),
                        "entity_id": str(r.get("entity_id") or ""),
                        "content": str(r.get("content") or "")[:8000],
                        "embedding": [float(x) for x in emb],
                    }
                )
            if payload:
                table.insert(payload)
                n += len(payload)
        return n
    except Exception as exc:
        logger.warning("Infinity upsert failed (non-fatal): %s", exc)
        return 0


def search_infinity_hybrid(
    query: str,
    *,
    book_ids: list[UUID] | None = None,
    query_vector: list[float] | None = None,
    top_k: int | None = None,
) -> tuple[list[UUID], str | None]:
    """Hybrid match_text + match_dense + weighted_sum → ranked entity ids.

    Returns (entity_ids, mode_tag). mode_tag is ``infinity_hybrid``,
    ``infinity_unavailable``, or None when disabled / empty query.
    """
    settings = get_settings()
    q = (query or "").strip()
    if not q or not settings.hybrid_search_enabled or not infinity_enabled():
        return [], None
    if not infinity_health():
        return [], "infinity_unavailable"

    if query_vector is None:
        from backend.services.embedding_client import EmbeddingError, embed_query, embedding_health

        if not embedding_health():
            return [], "infinity_unavailable"
        try:
            query_vector = embed_query(q)
        except EmbeddingError:
            return [], "infinity_unavailable"

    limit = int(top_k or settings.infinity_top_k or settings.vector_top_k)
    vw = float(settings.infinity_vector_similarity_weight)
    vw = min(1.0, max(0.0, vw))
    tw = round(1.0 - vw, 4)
    threshold = float(settings.infinity_similarity_threshold)

    try:
        table = ensure_table()
        cols_out = [
            "chunk_id",
            "source_type",
            "source_id",
            "book_id",
            "entity_id",
            "score()",
        ]
        filt = None
        if book_ids:
            parts = [f"book_id = '{_escape_literal(str(b))}'" for b in book_ids]
            filt = " OR ".join(parts)

        qvec = [float(x) for x in query_vector]

        def _run(fusion_method: str, fusion_params: dict | None):
            builder = table.output(cols_out)
            if filt:
                builder = builder.filter(filt)
            # RAGFlow order: term first, vector second → weights "term,vector"
            builder = builder.match_text("content", q, limit)
            builder = builder.match_dense("embedding", qvec, "float", "cosine", limit)
            kwargs: dict[str, Any] = {"method": fusion_method, "topn": limit}
            if fusion_params:
                kwargs["fusion_params"] = fusion_params
            return builder.fusion(**kwargs).to_pl()

        result = _run("weighted_sum", {"weights": f"{tw},{vw}"})
        if isinstance(result, tuple):
            df = result[0]
        else:
            df = result

        # Infinity 0.7.5 weighted_sum+cosine often yields SCORE=0; fall back to RRF ranking.
        max_score = 0.0
        if df is not None and getattr(df, "height", 0) > 0:
            sc_name = "SCORE" if "SCORE" in df.columns else (
                "score()" if "score()" in df.columns else None
            )
            if sc_name:
                try:
                    max_score = float(max(float(x) for x in df[sc_name].to_list()))
                except Exception:
                    max_score = 0.0
        if df is None or getattr(df, "height", 0) == 0 or max_score <= 0.0:
            result = _run("rrf", None)
            if isinstance(result, tuple):
                df = result[0]
            else:
                df = result
            # RRF scores are small (~1/(60+rank)); don't apply RAGFlow 0.2 threshold.
            apply_threshold = False
        else:
            apply_threshold = True
    except Exception as exc:
        logger.warning("Infinity hybrid search failed: %s", exc)
        return [], "infinity_unavailable"

    if df is None or getattr(df, "height", 0) == 0:
        return [], "infinity_hybrid"

    ranked: list[UUID] = []
    seen: set[UUID] = set()
    try:
        cols = list(df.columns)
        score_col = "SCORE" if "SCORE" in cols else ("score()" if "score()" in cols else None)
        entity_col = "entity_id" if "entity_id" in cols else None
        source_type_col = "source_type" if "source_type" in cols else None
        source_id_col = "source_id" if "source_id" in cols else None

        for i in range(df.height):
            score = 0.0
            if score_col:
                try:
                    score = float(df[score_col][i])
                except Exception:
                    score = 0.0
            if (
                apply_threshold
                and score_col is not None
                and not math.isnan(score)
                and score < threshold
            ):
                continue

            eid_raw = ""
            if entity_col:
                eid_raw = str(df[entity_col][i] or "").strip()
            if not eid_raw and source_type_col and source_id_col:
                st = str(df[source_type_col][i] or "")
                if st == "entity":
                    eid_raw = str(df[source_id_col][i] or "").strip()
            if not eid_raw:
                continue
            try:
                eid = UUID(eid_raw)
            except Exception:
                continue
            if eid in seen:
                continue
            seen.add(eid)
            ranked.append(eid)
            if len(ranked) >= limit:
                break
    except Exception as exc:
        logger.warning("Infinity result parse failed: %s", exc)
        return [], "infinity_unavailable"

    return ranked, "infinity_hybrid"


__all__ = [
    "clear_book_infinity",
    "search_infinity_hybrid",
    "upsert_infinity_rows",
    "InfinityError",
]
