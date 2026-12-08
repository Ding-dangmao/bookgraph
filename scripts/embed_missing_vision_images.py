#!/usr/bin/env python3
"""Embed IMAGE blocks that already have vision but no embedding_chunks row.

Incremental: does NOT wipe the book's existing text embeddings.

Examples::

    python scripts/embed_missing_vision_images.py
    python scripts/embed_missing_vision_images.py --loop --keep-alive --sleep 60
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("embed_vision_images")

_MAX_CHARS = 2000


def _image_content(block) -> str | None:
    from backend.services.vision_annotate import vision_from_meta

    meta = block.source_metadata if isinstance(block.source_metadata, dict) else {}
    vision = vision_from_meta(meta)
    if not vision:
        return None
    teaching_aux = (
        meta.get("teaching_aux") if isinstance(meta.get("teaching_aux"), dict) else {}
    )
    parts: list[str] = []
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
            f"{(e or {}).get('name', '')}"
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
    place_bits: list[str] = []
    for piece in (
        vision.get("placement_hint"),
        (vision.get("context") or {}).get("chapter_title")
        if isinstance(vision.get("context"), dict)
        else "",
        f"pdf_p{block.page_number}" if block.page_number is not None else "",
    ):
        s = str(piece or "").strip()
        if s:
            place_bits.append(s)
    if place_bits:
        parts.append("placement: " + " | ".join(place_bits))
    content = "\n".join(parts).strip()
    if len(content) < 12:
        return None
    return content[:_MAX_CHARS]


def embed_once() -> dict[str, Any]:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.core.enums import BlockType
    from backend.models.chapter import DocumentBlock
    from backend.services.embedding_client import EmbeddingError, embed_texts, embedding_health
    from backend.services.embedding_index import SOURCE_BLOCK, _batched, _upsert_rows
    from backend.services.infinity_index import upsert_infinity_rows

    if not embedding_health():
        logger.error("embedding service unavailable")
        return {"ok": False, "error": "embedding_unavailable", "upserted": 0, "missing": -1}

    settings = get_settings()
    batch_size = max(1, settings.embedding_batch_size)
    db: Session = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT db.id::text
                FROM document_blocks db
                JOIN books b ON b.id = db.book_id
                LEFT JOIN embedding_chunks ec
                  ON ec.source_type = 'document_block'
                 AND ec.source_id = db.id
                 AND ec.model = :model
                WHERE b.deleted_at IS NULL
                  AND coalesce(b.knowledge_meta->>'chapter_split_confirmed','')
                        IN ('true','True')
                  AND db.block_type = 'image'
                  AND coalesce(db.source_metadata->>'discarded','')
                      NOT IN ('true', 'True', '1')
                  AND db.source_metadata->'vision' IS NOT NULL
                  AND coalesce(db.source_metadata->'vision'->>'skipped','')
                      NOT IN ('true', 'True')
                  AND nullif(trim(db.source_metadata->'vision'->>'summary'), '')
                      IS NOT NULL
                  AND ec.id IS NULL
                ORDER BY db.book_id, db.page_number NULLS LAST, db.order_index
                """
            ),
            {"model": settings.embedding_model},
        ).fetchall()
        ids = [UUID(r[0]) for r in rows]
        logger.info(
            "missing vision-image embeddings: %s model=%s",
            len(ids),
            settings.embedding_model,
        )
        if not ids:
            return {
                "ok": True,
                "upserted": 0,
                "missing": 0,
                "prepared": 0,
                "model": settings.embedding_model,
            }

        prepared: list[dict[str, Any]] = []
        for i in range(0, len(ids), 200):
            chunk_ids = ids[i : i + 200]
            blocks = (
                db.query(DocumentBlock)
                .filter(
                    DocumentBlock.id.in_(chunk_ids),
                    DocumentBlock.block_type == BlockType.IMAGE.value,
                )
                .all()
            )
            by_id = {b.id: b for b in blocks}
            for bid in chunk_ids:
                b = by_id.get(bid)
                if b is None:
                    continue
                content = _image_content(b)
                if not content:
                    continue
                prepared.append(
                    {
                        "source_type": SOURCE_BLOCK,
                        "source_id": b.id,
                        "book_id": b.book_id,
                        "entity_id": None,
                        "content": content,
                    }
                )

        logger.info("prepared=%s / candidates=%s", len(prepared), len(ids))
        upserted = 0
        infinity_upserted = 0
        for bi, batch in enumerate(_batched(prepared, batch_size), 1):
            try:
                vectors = embed_texts([r["content"] for r in batch])
            except EmbeddingError as exc:
                logger.error("embed batch %s failed: %s", bi, exc)
                db.rollback()
                return {
                    "ok": False,
                    "error": str(exc),
                    "upserted": upserted,
                    "missing": len(ids),
                    "prepared": len(prepared),
                }
            rows_out = []
            infinity_rows = []
            for item, vec in zip(batch, vectors):
                chunk_id = uuid.uuid4()
                rows_out.append({**item, "embedding": vec, "id": chunk_id})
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
            upserted += _upsert_rows(db, rows_out)
            db.flush()
            infinity_upserted += upsert_infinity_rows(infinity_rows)
            db.commit()
            if bi % 5 == 0 or bi == 1:
                logger.info("batch %s upserted_so_far=%s", bi, upserted)

        return {
            "ok": True,
            "missing_candidates": len(ids),
            "prepared": len(prepared),
            "upserted": upserted,
            "infinity_upserted": infinity_upserted,
            "missing": max(0, len(ids) - upserted),
            "model": settings.embedding_model,
        }
    finally:
        db.close()


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--loop", action="store_true", help="Repeat until no missing (or keep-alive)")
    ap.add_argument(
        "--keep-alive",
        action="store_true",
        help="With --loop: idle-sleep and recheck after backlog clears",
    )
    ap.add_argument("--sleep", type=float, default=60.0, help="Seconds between rounds")
    ap.add_argument(
        "--idle-sleep",
        type=float,
        default=300.0,
        help="Seconds to sleep when nothing left (only with --keep-alive)",
    )
    args = ap.parse_args()

    while True:
        out = embed_once()
        print(json.dumps(out, ensure_ascii=False, default=str))
        if not args.loop:
            return 0 if out.get("ok") else 1
        missing = int(out.get("missing") or 0)
        if not out.get("ok"):
            time.sleep(max(15.0, float(args.sleep)))
            continue
        if missing <= 0 and int(out.get("upserted") or 0) == 0:
            if args.keep_alive:
                idle = max(30.0, float(args.idle_sleep))
                logger.info("vision-embed backlog cleared — idle %.0fs", idle)
                time.sleep(idle)
                continue
            logger.info("vision-embed backlog cleared — exiting")
            return 0
        time.sleep(max(5.0, float(args.sleep)))


if __name__ == "__main__":
    raise SystemExit(main())
