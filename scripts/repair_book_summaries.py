#!/usr/bin/env python3
"""Repair degraded summaries for one book (section / chapter / overview / entity).

Why: older pipeline runs hit rate limits and silently fell back to extractive
text (raw body prefix) for sections, concatenated raw section texts for
chapters, and an extractive stub for the book overview. This script rewrites
only the degraded rows so no source text is lost or duplicated.

    # dry run: report what would be repaired
    python scripts/repair_book_summaries.py --book f6eb1896 --dry-run

    # full repair through the local Qwen4-35B (llama.cpp) server
    python scripts/repair_book_summaries.py --book f6eb1896 --all

    # sections only, first 20 rows (smoke test)
    python scripts/repair_book_summaries.py --book f6eb1896 --sections --limit-sections 20
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, text

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import EntityTextSummary, SectionSummary
from backend.services.book_overview import summarize_book_overview
from backend.services.chapter_summarize import summarize_book_chapters
from backend.services.entity_text_summarize import summarize_book_entity_texts
from backend.services.section_summarize import _SECTION_SYSTEM, _block_text
from backend.services.summary_llm import (
    clean_summary_text,
    map_summary_llm,
    utcnow_iso,
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
logger = logging.getLogger("repair_summaries")

# Anything that shows a summary is NOT a real LLM abstraction of the text.
_ARTIFACT_RE = re.compile(r"\[图\s*id=|caption=|language\s+chinese", re.I)
SECTIONS_PER_CHUNK = 120


def _resolve_book(db, book_arg: str) -> tuple[UUID, str]:
    if re.fullmatch(r"[0-9a-f-]{8,36}", book_arg, re.I):
        row = db.execute(
            text("select id, title from books where id::text like :q"),
            {"q": f"{book_arg}%"},
        ).first()
    else:
        row = db.execute(
            text("select id, title from books where title ilike :q order by title limit 1"),
            {"q": f"%{book_arg}%"},
        ).first()
    if not row:
        raise SystemExit(f"book not found: {book_arg}")
    return row[0], row[1] or ""


def _section_is_bad(row: SectionSummary) -> bool:
    meta = row.summary_meta or {}
    if str(meta.get("origin") or "").lower() != "llm":
        return True
    body = (row.summary or "").strip()
    if len(body) < 40:
        return True
    return bool(_ARTIFACT_RE.search(body))


def _chapter_is_bad(row) -> bool:
    meta = row.summary_meta or {}
    origin = str(meta.get("origin") or "").lower()
    body = (row.summary or "").strip()
    if origin not in {"llm_sections", "windowed", "llm_blocks"}:
        return True
    if _ARTIFACT_RE.search(body):
        return True
    return len(body) >= 2000


def _section_rows(db, book_id: UUID) -> list[SectionSummary]:
    return list(
        db.scalars(
            select(SectionSummary)
            .where(SectionSummary.book_id == book_id)
            .order_by(SectionSummary.order_index.asc())
        ).all()
    )


def _rebuild_bodies(
    db, book_id: UUID, rows: list[SectionSummary]
) -> dict[UUID, str]:
    """Reconstruct each section's source text from its block id range."""
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    pos = {b.id: i for i, b in enumerate(blocks)}
    out: dict[UUID, str] = {}
    for row in rows:
        start = pos.get(row.block_id_start) if row.block_id_start else None
        if start is None:
            out[row.id] = ""
            continue
        # block_start/block_end can be far apart after TOC re-hangs, so bound the
        # slice by the recorded block_count / char_count instead of the end id.
        meta = row.summary_meta or {}
        count = int(meta.get("block_count") or 0)
        target = int(meta.get("char_count") or 0)
        target = min(max(target, 200), 6000)
        if count <= 0:
            end = pos.get(row.block_id_end) if row.block_id_end else None
            count = (end - start + 1) if (end is not None and end >= start) else 1
            count = min(count, 64)
        parts: list[str] = []
        acc = 0
        for block in blocks[start : start + max(1, count)]:
            piece = _block_text(block)
            if not piece:
                continue
            parts.append(piece)
            acc += len(piece) + 1
            if acc >= int(target * 1.3) and acc >= 600:
                break
        out[row.id] = "\n".join(parts).strip()
    return out


def repair_sections(
    db, book_id: UUID, *, force: bool = False, limit: int | None = None
) -> dict:
    rows = _section_rows(db, book_id)
    targets = rows if force else [r for r in rows if _section_is_bad(r)]
    if limit:
        targets = targets[:limit]
    if not targets:
        return {"targets": 0, "repaired": 0, "failed": 0}

    bodies = _rebuild_bodies(db, book_id, targets)
    repaired = failed = empty_body = 0
    started = time.time()

    for offset in range(0, len(targets), SECTIONS_PER_CHUNK):
        chunk = targets[offset : offset + SECTIONS_PER_CHUNK]
        jobs, keep = [], []
        for row in chunk:
            body = bodies.get(row.id) or ""
            if len(body) < 40:
                empty_body += 1
                continue
            jobs.append(
                {
                    "title": str(row.heading_title or "段组"),
                    "body": body,
                }
            )
            keep.append(row)
        if not jobs:
            continue

        results = map_summary_llm(jobs, system=_SECTION_SYSTEM)
        for row, (summary, model_name) in zip(keep, results):
            if not summary:
                failed += 1
                continue
            meta = dict(row.summary_meta or {})
            meta.update(
                {
                    "model": model_name,
                    "origin": "llm",
                    "updated_at": utcnow_iso(),
                    "repaired_from": "extractive_repair",
                }
            )
            row.summary = clean_summary_text(summary, 800)
            row.summary_meta = meta
            repaired += 1
        db.commit()
        done = min(offset + len(chunk), len(targets))
        rate = done / max(1e-6, time.time() - started)
        logger.info(
            "sections %s/%s repaired=%s failed=%s (%.2f rows/s)",
            done,
            len(targets),
            repaired,
            failed,
            rate,
        )

    return {
        "targets": len(targets),
        "repaired": repaired,
        "failed": failed,
        "empty_body": empty_body,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--book", required=True, help="book id prefix or title substring")
    parser.add_argument("--sections", action="store_true", help="repair degraded sections")
    parser.add_argument("--chapters", action="store_true", help="regenerate chapter summaries")
    parser.add_argument("--overview", action="store_true", help="regenerate book overview")
    parser.add_argument("--entities", action="store_true", help="fill entity text summaries")
    parser.add_argument("--all", action="store_true", help="all of the above")
    parser.add_argument(
        "--force-sections",
        action="store_true",
        help="rebuild every section summary, not just degraded ones",
    )
    parser.add_argument("--limit-sections", type=int, default=None)
    parser.add_argument("--model", default="llamacpp/qwen4-35b", help="forced model id")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    do_sections = args.sections or args.all
    do_chapters = args.chapters or args.all
    do_overview = args.overview or args.all
    do_entities = args.entities or args.all
    if not any([do_sections, do_chapters, do_overview, do_entities]) and not args.dry_run:
        parser.error("pick at least one of --sections/--chapters/--overview/--entities/--all")

    if args.model:
        get_settings().summary_force_model = args.model
    logger.info("forced summary model: %s", get_settings().summary_force_model or "(pool)")

    db = SessionLocal()
    try:
        book_id, title = _resolve_book(db, args.book)
        logger.info("book %s %s", book_id, title)

        sections = _section_rows(db, book_id)
        bad_sections = [r for r in sections if _section_is_bad(r)]
        chapter_rows = list(
            db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all()
        )
        bad_chapters = [c for c in chapter_rows if _chapter_is_bad(c)]
        entity_rows = int(
            db.scalar(
                select(EntityTextSummary.id)
                .where(EntityTextSummary.book_id == book_id)
                .limit(1)
            )
            is not None
        )
        logger.info(
            "precheck: sections %s/%s degraded | chapters %s/%s bad | entity rows present=%s",
            len(bad_sections),
            len(sections),
            len(bad_chapters),
            len(chapter_rows),
            entity_rows,
        )
        if args.dry_run:
            for row in bad_sections[:10]:
                logger.info(
                    "  section#%s %s: %s",
                    row.order_index,
                    (row.heading_title or "")[:30],
                    (row.summary or "")[:70].replace("\n", " "),
                )
            return 0

        if do_sections:
            logger.info("== sections ==")
            logger.info(
                "sections result: %s",
                repair_sections(
                    db,
                    book_id,
                    force=args.force_sections,
                    limit=args.limit_sections,
                ),
            )

        if do_chapters:
            logger.info("== chapters ==")
            stats = summarize_book_chapters(
                db, book_id=book_id, only_empty=False, force=True
            )
            db.commit()
            logger.info("chapters result: %s", stats)

        if do_overview:
            logger.info("== overview ==")
            stats = summarize_book_overview(db, book_id=book_id, force=True)
            db.commit()
            logger.info("overview result: %s", stats)

        if do_entities:
            logger.info("== entities ==")
            stats = summarize_book_entity_texts(db, book_id=book_id, force=True)
            db.commit()
            logger.info("entities result: %s", stats)

        logger.info("done at %s", datetime.now(timezone.utc).isoformat())
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
