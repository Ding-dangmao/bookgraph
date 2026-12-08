"""Semantic / hybrid search over IMAGE document blocks (词义搜图)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.enums import BlockType
from backend.models.chapter import DocumentBlock
from backend.services.book_images import serialize_image_block
from backend.services.embedding_index import SOURCE_BLOCK
from backend.services.knowledge_search import rrf_fuse

logger = logging.getLogger(__name__)


_LOW_VALUE_HINTS = (
    "提示",
    "注意",
    "思考",
    "练习",
    "小结",
    "目录",
    "附录",
    "空白",
)


def _is_useful_image_payload(payload: dict[str, Any]) -> bool:
    """Filter obvious low-value crops for gallery/search UX."""
    if not isinstance(payload, dict):
        return False
    # User-deleted 废图 — never surface in search / creation.
    if payload.get("discarded") in (True, "true", "True", "1", 1):
        return False
    # Explicitly skipped by vision trivial filter -> hide.
    if payload.get("vision_skipped"):
        return False

    caption = str(payload.get("caption") or payload.get("content") or "").strip()
    fig_id = str(payload.get("figure_id") or "").strip()
    vision_summary = str(payload.get("vision_summary") or "").strip()
    teaching = str(payload.get("teaching_point") or "").strip()
    obj = str(payload.get("object_identity") or "").strip()

    # If vision already produced meaningful semantics, keep.
    if vision_summary or teaching or obj:
        return True

    # No semantic annotation yet: only keep likely real figures.
    has_fig_marker = bool(fig_id) or bool(
        __import__("re").search(r"图\s*\d+\s*[-–—]\s*\d+", caption)
    )
    if has_fig_marker and len(caption) >= 6:
        return True

    # Generic tiny labels / UI scraps are low-value for global search.
    if len(caption) <= 12 and any(h in caption for h in _LOW_VALUE_HINTS):
        return False

    # Fallback: require enough textual substance.
    return len(caption) >= 18


def _lexical_image_ids(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None,
    limit: int = 60,
) -> list[UUID]:
    q = (query or "").strip()
    if not q:
        return []
    ids: list[UUID] = []
    seen: set[UUID] = set()

    # Primary: ILIKE over IMAGE block content + caption/vision JSON (no pgvector needed).
    like = f"%{q}%"
    params: dict[str, Any] = {"like": like, "lim": limit}
    from backend.services.chapter_gate import chapter_split_confirmed_sql

    sql_like = f"""
        SELECT db.id
        FROM document_blocks db
        JOIN books b ON b.id = db.book_id
        WHERE b.deleted_at IS NULL
          AND {chapter_split_confirmed_sql('b')}
          AND lower(db.block_type) = 'image'
          AND coalesce(db.source_metadata->>'discarded','') NOT IN ('true','True','1')
          AND (
            db.content ILIKE :like
            OR coalesce(db.source_metadata->>'caption_text','') ILIKE :like
            OR coalesce(db.source_metadata->>'caption','') ILIKE :like
            OR coalesce(db.source_metadata->'teaching_aux'->>'figure_id','') ILIKE :like
            OR coalesce(db.source_metadata->'teaching_aux'->>'figure_title','') ILIKE :like
            OR coalesce(db.source_metadata->'vision'->>'summary','') ILIKE :like
            OR coalesce(db.source_metadata->'vision'->>'teaching_point','') ILIKE :like
            OR coalesce(db.source_metadata->'vision'->>'object_identity','') ILIKE :like
            OR coalesce(db.source_metadata->'vision'->>'keywords','') ILIKE :like
          )
    """
    if book_ids:
        sql_like += " AND db.book_id = ANY(:books)"
        params["books"] = [str(b) for b in book_ids]
    sql_like += " ORDER BY db.page_number NULLS LAST, db.order_index LIMIT :lim"
    try:
        for row in db.execute(text(sql_like), params).fetchall():
            bid = UUID(str(row[0]))
            if bid not in seen:
                seen.add(bid)
                ids.append(bid)
    except Exception:
        db.rollback()

    if len(ids) >= min(10, limit):
        return ids[:limit]

    # Optional FTS over embedding text when available (caption+vision indexed).
    params_fts: dict[str, Any] = {"q": q, "lim": limit, "stype": SOURCE_BLOCK}
    from backend.services.chapter_gate import chapter_split_confirmed_sql

    sql_fts = f"""
        SELECT ec.source_id
        FROM embedding_chunks ec
        JOIN document_blocks db ON db.id = ec.source_id
        JOIN books b ON b.id = db.book_id
        WHERE b.deleted_at IS NULL
          AND {chapter_split_confirmed_sql('b')}
          AND ec.source_type = :stype
          AND lower(db.block_type) = 'image'
          AND coalesce(db.source_metadata->>'discarded','') NOT IN ('true','True','1')
          AND ec.content_tsv @@ plainto_tsquery('simple', :q)
    """
    if book_ids:
        sql_fts += " AND ec.book_id = ANY(:books)"
        params_fts["books"] = [str(b) for b in book_ids]
    sql_fts += " LIMIT :lim"
    try:
        for row in db.execute(text(sql_fts), params_fts).fetchall():
            bid = UUID(str(row[0]))
            if bid not in seen:
                seen.add(bid)
                ids.append(bid)
    except Exception:
        db.rollback()
    return ids[:limit]


def _vector_image_ids(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None,
    top_k: int = 40,
) -> tuple[list[UUID], str | None]:
    from backend.services.embedding_client import EmbeddingError, embed_query, embedding_health

    settings = get_settings()
    if not settings.hybrid_search_enabled:
        return [], None
    if not embedding_health():
        return [], "vector_unavailable"
    try:
        vec = embed_query(query)
    except EmbeddingError:
        return [], "vector_unavailable"

    vec_lit = "[" + ",".join(str(float(x)) for x in vec) + "]"
    max_dist = float(settings.vector_max_distance)
    params: dict[str, Any] = {
        "qvec": vec_lit,
        "lim": top_k,
        "max_dist": max_dist,
        "stype": SOURCE_BLOCK,
    }
    from backend.services.chapter_gate import chapter_split_confirmed_sql

    sql = f"""
        SELECT ec.source_id, ec.embedding <=> CAST(:qvec AS vector) AS dist
        FROM embedding_chunks ec
        JOIN document_blocks db ON db.id = ec.source_id
        JOIN books b ON b.id = db.book_id
        WHERE b.deleted_at IS NULL
          AND {chapter_split_confirmed_sql('b')}
          AND ec.source_type = :stype
          AND lower(db.block_type) = 'image'
          AND coalesce(db.source_metadata->>'discarded','') NOT IN ('true','True','1')
          AND (ec.embedding <=> CAST(:qvec AS vector)) <= :max_dist
    """
    if book_ids:
        sql += " AND ec.book_id = ANY(:books)"
        params["books"] = [str(b) for b in book_ids]
    sql += " ORDER BY dist ASC LIMIT :lim"
    try:
        rows = db.execute(text(sql), params).fetchall()
    except Exception:
        db.rollback()
        return [], "vector_unavailable"

    ranked: list[UUID] = []
    seen: set[UUID] = set()
    for row in rows:
        bid = UUID(str(row[0]))
        if bid in seen:
            continue
        seen.add(bid)
        ranked.append(bid)
    return ranked, ("vector_bge" if ranked else None)


def build_image_queries(
    query: str,
    *,
    context: list[str] | str | None = None,
    max_queries: int = 5,
) -> list[str]:
    """Split a user question (+ optional context) into embeddable image queries.

    Always keeps the full query first, then term fragments / context snippets so
    hybrid search can hit figures that only match a sub-concept.
    """
    from backend.services.knowledge_search import extract_terms

    q = (query or "").strip()
    out: list[str] = []
    seen: set[str] = set()

    def _add(s: str) -> None:
        t = " ".join((s or "").split()).strip()
        if len(t) < 2:
            return
        key = t.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(t)

    _add(q)
    for term in extract_terms(q):
        _add(term)
        if len(out) >= max_queries:
            break

    ctx_items: list[str] = []
    if isinstance(context, str) and context.strip():
        ctx_items = [context.strip()]
    elif isinstance(context, list):
        ctx_items = [str(x).strip() for x in context if str(x).strip()]

    for raw in ctx_items:
        # Prefer short context phrases; long evidence → extract terms only.
        if len(raw) <= 48:
            _add(raw)
        else:
            for term in extract_terms(raw)[:3]:
                _add(term)
        if len(out) >= max_queries:
            break

    return out[:max_queries] if out else ([q] if q else [])


def _search_images_single(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None,
    limit: int,
) -> tuple[list[UUID], dict[UUID, float], list[str]]:
    """One-query hybrid rank → (ordered ids, score_map, modes)."""
    q = (query or "").strip()
    settings = get_settings()
    modes: list[str] = []
    lexical = _lexical_image_ids(db, q, book_ids=book_ids, limit=max(limit * 2, 40))
    if lexical:
        modes.append("lexical")
    vector, vmode = _vector_image_ids(
        db, q, book_ids=book_ids, top_k=max(limit * 2, 40)
    )
    if vmode:
        modes.append(vmode)

    ranked_lists: list[list[UUID]] = []
    if lexical:
        ranked_lists.append(lexical)
    if vector:
        ranked_lists.append(vector)

    if len(ranked_lists) >= 2:
        modes.append("rrf")
        scores = rrf_fuse(ranked_lists, k=settings.rrf_k)
        ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        block_ids = [bid for bid, _ in ordered[:limit]]
        score_map = {bid: sc for bid, sc in ordered}
    elif ranked_lists:
        block_ids = ranked_lists[0][:limit]
        score_map = {bid: float(limit - i) for i, bid in enumerate(block_ids)}
    else:
        block_ids, score_map = [], {}
    return block_ids, score_map, modes


def search_images(
    db: Session,
    query: str,
    *,
    book_ids: list[UUID] | None = None,
    limit: int = 24,
    context: list[str] | str | None = None,
    split_query: bool = True,
) -> dict[str, Any]:
    """Hybrid image search: vector + lexical over IMAGE blocks, RRF fused.

    When ``split_query`` is true (default), the user utterance is split into the
    full sentence plus term/context fragments; each fragment is embedded/searched
    and results are fused again with RRF.
    """
    q = (query or "").strip()
    limit = max(1, min(int(limit), 100))
    if not q:
        return {
            "query": q,
            "queries_used": [],
            "modes": [],
            "items": [],
            "total": 0,
            "limit": limit,
        }

    settings = get_settings()
    queries = (
        build_image_queries(q, context=context, max_queries=5)
        if split_query
        else [q]
    )
    if not queries:
        queries = [q]

    all_lists: list[list[UUID]] = []
    modes: list[str] = []
    for sub_q in queries:
        ids, _scores, sub_modes = _search_images_single(
            db, sub_q, book_ids=book_ids, limit=max(limit, 24)
        )
        if ids:
            all_lists.append(ids)
        for m in sub_modes:
            tag = m if len(queries) == 1 else f"{m}:{sub_q[:24]}"
            if tag not in modes:
                modes.append(tag)

    if len(all_lists) >= 2:
        modes.append("multi_query_rrf")
        scores = rrf_fuse(all_lists, k=settings.rrf_k)
        ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        block_ids = [bid for bid, _ in ordered[:limit]]
        score_map = {bid: sc for bid, sc in ordered}
    elif all_lists:
        block_ids = all_lists[0][:limit]
        score_map = {bid: float(limit - i) for i, bid in enumerate(block_ids)}
    else:
        return {
            "query": q,
            "queries_used": queries,
            "modes": modes,
            "items": [],
            "total": 0,
            "limit": limit,
        }

    blocks = list(
        db.scalars(
            select(DocumentBlock).where(
                DocumentBlock.id.in_(block_ids),
                DocumentBlock.block_type == BlockType.IMAGE.value,
            )
        ).all()
    )
    by_id = {b.id: b for b in blocks}
    # Attach book titles for global gallery UX.
    book_title_map: dict[str, str] = {}
    book_ids_found = {str(b.book_id) for b in blocks if b.book_id}
    if book_ids_found:
        from backend.models.book import Book

        for book in db.scalars(
            select(Book).where(Book.id.in_([UUID(x) for x in book_ids_found]))
        ).all():
            book_title_map[str(book.id)] = book.title or str(book.id)[:8]
    items: list[dict[str, Any]] = []
    for bid in block_ids:
        block = by_id.get(bid)
        if block is None:
            continue
        payload = serialize_image_block(db, block.book_id, block)
        if not _is_useful_image_payload(payload):
            continue
        payload["score"] = round(float(score_map.get(bid, 0.0)), 6)
        payload["book_title"] = book_title_map.get(str(block.book_id), "")
        items.append(payload)

    return {
        "query": q,
        "queries_used": queries,
        "modes": modes,
        "items": items,
        "total": len(items),
        "limit": limit,
    }


__all__ = ["search_images", "build_image_queries"]
