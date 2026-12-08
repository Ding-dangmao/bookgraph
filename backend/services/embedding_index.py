"""Build / upsert embedding_chunks for hybrid search."""

from __future__ import annotations

import json
import uuid
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.embedding import EmbeddingChunk
from backend.models.graph import Entity, EntityBook, Evidence, KnowledgeUnit
from backend.models.summary import EntityTextSummary, SectionSummary
from backend.services.embedding_client import EmbeddingError, embed_texts, embedding_health


SOURCE_ENTITY = "entity"
SOURCE_UNIT = "knowledge_unit"
SOURCE_BLOCK = "document_block"
SOURCE_SECTION_SUMMARY = "section_summary"
SOURCE_ENTITY_TEXT_SUMMARY = "entity_text_summary"
SOURCE_CHAPTER_SUMMARY = "chapter_summary"

_MAX_CHARS = 2000
_MIN_BLOCK_CHARS = 20


def _entity_text(e: Entity) -> str:
    aliases = e.aliases or []
    if isinstance(aliases, str):
        try:
            aliases = json.loads(aliases)
        except Exception:
            aliases = [aliases]
    alias_s = "、".join(str(a) for a in aliases if a)
    parts = [e.name or "", e.canonical_name or "", alias_s, e.description or ""]
    return "\n".join(p for p in parts if p).strip()[:_MAX_CHARS]


def _batched(items: list[Any], size: int) -> Iterable[list[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _upsert_rows(
    db: Session,
    rows: list[dict[str, Any]],
) -> int:
    """Upsert embedding rows via raw SQL (handles vector cast)."""
    if not rows:
        return 0
    settings = get_settings()
    model = settings.embedding_model
    n = 0
    for row in rows:
        emb = row["embedding"]
        vec_lit = "[" + ",".join(str(float(x)) for x in emb) + "]"
        db.execute(
            text(
                """
                INSERT INTO embedding_chunks (
                    id, source_type, source_id, book_id, entity_id,
                    content, embedding, model, updated_at
                ) VALUES (
                    :id, :source_type, :source_id, :book_id, :entity_id,
                    :content, CAST(:embedding AS vector), :model, now()
                )
                ON CONFLICT (source_type, source_id) DO UPDATE SET
                    book_id = EXCLUDED.book_id,
                    entity_id = EXCLUDED.entity_id,
                    content = EXCLUDED.content,
                    embedding = EXCLUDED.embedding,
                    model = EXCLUDED.model,
                    updated_at = now()
                """
            ),
            {
                "id": str(row.get("id") or uuid.uuid4()),
                "source_type": row["source_type"],
                "source_id": str(row["source_id"]),
                "book_id": str(row["book_id"]) if row.get("book_id") else None,
                "entity_id": str(row["entity_id"]) if row.get("entity_id") else None,
                "content": row["content"],
                "embedding": vec_lit,
                "model": model,
            },
        )
        n += 1
    return n


def index_book_embeddings(
    db: Session,
    book_id: UUID,
    *,
    include_blocks: bool = True,
    include_summaries: bool = True,
) -> dict[str, Any]:
    """Index entities / units / blocks / summaries for one book."""
    from backend.services.chapter_gate import require_book_chapter_confirmed

    require_book_chapter_confirmed(db, book_id, action="向量索引")

    if not embedding_health():
        raise EmbeddingError("embedding service unavailable")

    settings = get_settings()
    batch_size = max(1, settings.embedding_batch_size)

    # Full rebuild: drop this book's prior vectors (any model) then rewrite.
    db.execute(delete(EmbeddingChunk).where(EmbeddingChunk.book_id == book_id))
    db.flush()

    entity_ids = list(
        db.scalars(select(EntityBook.entity_id).where(EntityBook.book_id == book_id)).all()
    )
    entities = list(db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()) if entity_ids else []
    entities_by_id = {e.id: e for e in entities}

    prepared: list[dict[str, Any]] = []
    for e in entities:
        content = _entity_text(e)
        if not content:
            continue
        prepared.append(
            {
                "source_type": SOURCE_ENTITY,
                "source_id": e.id,
                "book_id": book_id,
                "entity_id": e.id,
                "content": content,
            }
        )

    units = []
    if entity_ids:
        units = list(
            db.scalars(
                select(KnowledgeUnit).where(KnowledgeUnit.entity_id.in_(entity_ids))
            ).all()
        )
    for u in units:
        content = "\n".join(
            p for p in [u.title or "", u.content or ""] if p
        ).strip()[:_MAX_CHARS]
        if len(content) < 4:
            continue
        prepared.append(
            {
                "source_type": SOURCE_UNIT,
                "source_id": u.id,
                "book_id": book_id,
                "entity_id": u.entity_id,
                "content": content,
            }
        )

    block_count_src = 0
    if include_blocks:
        blocks = list(
            db.scalars(
                select(DocumentBlock).where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.content.is_not(None),
                )
            ).all()
        )
        block_ids = [b.id for b in blocks]
        block_entity: dict[UUID, UUID] = {}
        if block_ids:
            for ev in db.scalars(
                select(Evidence).where(
                    Evidence.block_id.in_(block_ids),
                    Evidence.entity_id.is_not(None),
                )
            ).all():
                if ev.block_id and ev.entity_id and ev.block_id not in block_entity:
                    block_entity[ev.block_id] = ev.entity_id
        for b in blocks:
            content = (b.content or "").strip()
            # IMAGE blocks: only after vision annotate (summary). Never index
            # caption-only / pre-vision scraps; skipped trivials stay out.
            if (b.block_type or "").lower() == "image":
                from backend.services.book_images import is_image_discarded
                from backend.services.vision_annotate import vision_from_meta

                meta = b.source_metadata if isinstance(b.source_metadata, dict) else {}
                if is_image_discarded(b):
                    continue
                vision = vision_from_meta(meta)
                if not vision:
                    continue
                parts: list[str] = []
                teaching_aux = (
                    meta.get("teaching_aux")
                    if isinstance(meta.get("teaching_aux"), dict)
                    else {}
                )
                # Images are independently searchable. Context only soft-hints placement;
                # identity comes from the figure itself (object / caption / vision).
                for piece in (
                    vision.get("object_identity"),
                    teaching_aux.get("figure_id"),
                    teaching_aux.get("figure_title"),
                    meta.get("caption_text"),
                    vision.get("summary"),
                    vision.get("teaching_point"),
                    " ".join(vision.get("keywords") or [])
                    if isinstance(vision.get("keywords"), list)
                    else "",
                    " ".join(
                        f"{(e or {}).get('name','')}"
                        for e in (vision.get("entities") or [])
                        if isinstance(e, dict)
                    ),
                    " ".join(vision.get("suitable_contexts") or [])
                    if isinstance(vision.get("suitable_contexts"), list)
                    else "",
                    " ".join(vision.get("prerequisite_concepts") or [])
                    if isinstance(vision.get("prerequisite_concepts"), list)
                    else "",
                ):
                    s = str(piece or "").strip()
                    if s:
                        parts.append(s)
                # Soft placement signals (not required to retrieve the image)
                place_bits: list[str] = []
                for piece in (
                    vision.get("placement_hint"),
                    (vision.get("context") or {}).get("chapter_title")
                    if isinstance(vision.get("context"), dict)
                    else "",
                    f"pdf_p{b.page_number}" if b.page_number is not None else "",
                ):
                    s = str(piece or "").strip()
                    if s:
                        place_bits.append(s)
                if place_bits:
                    parts.append("placement: " + " | ".join(place_bits))
                content = "\n".join(parts).strip()
                if len(content) < 12:
                    continue
            elif len(content) < _MIN_BLOCK_CHARS:
                continue
            block_count_src += 1
            prepared.append(
                {
                    "source_type": SOURCE_BLOCK,
                    "source_id": b.id,
                    "book_id": book_id,
                    "entity_id": block_entity.get(b.id),
                    "content": content[:_MAX_CHARS],
                }
            )

    summary_counts = {"section": 0, "entity_text": 0, "chapter": 0}
    if include_summaries:
        for sec in db.scalars(
            select(SectionSummary).where(SectionSummary.book_id == book_id)
        ).all():
            content = f"【段组】{sec.heading_title or ''}\n{sec.summary or ''}".strip()
            if len(content) < 8:
                continue
            prepared.append(
                {
                    "source_type": SOURCE_SECTION_SUMMARY,
                    "source_id": sec.id,
                    "book_id": book_id,
                    "entity_id": None,
                    "content": content[:_MAX_CHARS],
                }
            )
            summary_counts["section"] += 1

        for ets in db.scalars(
            select(EntityTextSummary).where(EntityTextSummary.book_id == book_id)
        ).all():
            ent = entities_by_id.get(ets.entity_id)
            name = ent.name if ent else str(ets.entity_id)
            content = f"【实体原文】{name}\n{ets.summary or ''}".strip()
            if len(content) < 8:
                continue
            prepared.append(
                {
                    "source_type": SOURCE_ENTITY_TEXT_SUMMARY,
                    "source_id": ets.id,
                    "book_id": book_id,
                    "entity_id": ets.entity_id,
                    "content": content[:_MAX_CHARS],
                }
            )
            summary_counts["entity_text"] += 1

        for ch in db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all():
            if not (ch.summary or "").strip():
                continue
            content = f"【章节摘要】{ch.title}\n{ch.summary}".strip()
            prepared.append(
                {
                    "source_type": SOURCE_CHAPTER_SUMMARY,
                    "source_id": ch.id,
                    "book_id": book_id,
                    "entity_id": None,
                    "content": content[:_MAX_CHARS],
                }
            )
            summary_counts["chapter"] += 1

    from backend.services.infinity_index import clear_book_infinity, upsert_infinity_rows

    # Rebuild book slice in Infinity after PG upserts (non-fatal on failure).
    clear_book_infinity(book_id)

    upserted = 0
    infinity_upserted = 0
    for batch in _batched(prepared, batch_size):
        vectors = embed_texts([r["content"] for r in batch])
        rows = []
        infinity_rows = []
        for item, vec in zip(batch, vectors):
            chunk_id = uuid.uuid4()
            rows.append({**item, "embedding": vec, "id": chunk_id})
            infinity_rows.append(
                {
                    "chunk_id": chunk_id,
                    "source_type": item["source_type"],
                    "source_id": item["source_id"],
                    "book_id": item.get("book_id"),
                    "entity_id": item.get("entity_id"),
                    "content": item["content"],
                    "embedding": vec,
                }
            )
        upserted += _upsert_rows(db, rows)
        db.flush()
        infinity_upserted += upsert_infinity_rows(infinity_rows)
        # Commit per batch so long books show progress and survive mid-run crashes.
        db.commit()

    return {
        "book_id": str(book_id),
        "entities": len(entities),
        "units": len(units),
        "blocks_indexed": sum(1 for r in prepared if r["source_type"] == SOURCE_BLOCK),
        "blocks_candidates": block_count_src,
        "summaries_indexed": summary_counts,
        "upserted": upserted,
        "infinity_upserted": infinity_upserted,
        "model": settings.embedding_model,
    }


def clear_book_embeddings(db: Session, book_id: UUID) -> int:
    result = db.execute(
        delete(EmbeddingChunk).where(EmbeddingChunk.book_id == book_id)
    )
    db.commit()
    try:
        from backend.services.infinity_index import clear_book_infinity

        clear_book_infinity(book_id)
    except Exception:
        pass
    return result.rowcount or 0


__all__ = [
    "index_book_embeddings",
    "clear_book_embeddings",
    "SOURCE_ENTITY",
    "SOURCE_UNIT",
    "SOURCE_BLOCK",
    "SOURCE_SECTION_SUMMARY",
    "SOURCE_ENTITY_TEXT_SUMMARY",
    "SOURCE_CHAPTER_SUMMARY",
]
