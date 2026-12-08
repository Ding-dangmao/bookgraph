#!/usr/bin/env python3
"""Restore chapter-level nodes under coarse (part-only) TOC trees.

Many PDFs only ship part-level bookmarks (第五部分/第六部分…). Applying such a TOC
replaced the chapter tree with those few entries, so book learning modules could
only cover whole parts. Body headings still contain ``第N章`` lines, so this
script promotes them under the containing part, re-hangs blocks, and refreshes
the stored overview + section summaries.

    python scripts/repair_coarse_chapters.py --book 投资分析与组合管理
    python scripts/repair_coarse_chapters.py --book all --dry-run
"""

from __future__ import annotations

import argparse
import sys
from uuid import UUID

from sqlalchemy import func, select, text

from backend.core.database import SessionLocal
from backend.models.book import Book
from backend.models.chapter import Chapter
from backend.services.book_overview import summarize_book_overview
from backend.services.toc_guide import expand_chapters_from_body_headings


def _resolve_books(db, book_arg: str) -> list[tuple[UUID, str]]:
    if book_arg in {"", "all"}:
        rows = db.execute(text("select id, title from books order by title")).all()
        return [(r[0], r[1] or "") for r in rows]
    rows = db.execute(
        text("select id, title from books where title ilike :q or id::text = :q"),
        {"q": f"%{book_arg}%"},
    ).all()
    return [(r[0], r[1] or "") for r in rows]


def _chapter_shape(db, book_id: UUID) -> tuple[int, int]:
    total = int(
        db.scalar(select(func.count()).select_from(Chapter).where(Chapter.book_id == book_id))
        or 0
    )
    deep = int(
        db.scalar(
            select(func.count())
            .select_from(Chapter)
            .where(Chapter.book_id == book_id, Chapter.level >= 2)
        )
        or 0
    )
    return total, deep


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--book", default="all", help="title substring, book id, or all")
    parser.add_argument("--dry-run", action="store_true", help="report only, no writes")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        targets = _resolve_books(db, args.book)
        if not targets:
            print("no matching books")
            return 1
        for book_id, title in targets:
            total, deep = _chapter_shape(db, book_id)
            print(f"\n== {title}  ({book_id})  chapters={total} deep(level>=2)={deep}")
            if args.dry_run:
                continue
            stats = expand_chapters_from_body_headings(db, book_id)
            total2, deep2 = _chapter_shape(db, book_id)
            print(
                f"   candidates={stats['candidates']} added={stats['added']}"
                f" filled_ends={stats.get('filled', 0)}"
                f" -> chapters={total2} deep={deep2}"
            )
            if stats["added"] or stats.get("filled"):
                try:
                    ov = summarize_book_overview(db, book_id=book_id, force=True)
                    db.commit()
                    print(f"   overview refreshed: {ov}")
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    print(f"   overview refresh failed: {exc}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
