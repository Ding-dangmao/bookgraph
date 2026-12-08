#!/usr/bin/env python3
"""Read-only audit of summary coverage before/after the hierarchical rework.

Reports, per book:
  - section windows and their summary volume
  - chapter input size (section summaries or window bodies) and reduce batches
  - how many chapters would lose text under the old single-prompt cap
  - what the book overview would actually see (context size + chapter coverage)

    python scripts/audit_summary_coverage.py --book pathology
"""

from __future__ import annotations

import argparse
import sys
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.services.book_overview import _gather_context
from backend.services.chapter_summarize import (
    _SKIP_TITLES,
    _build_windows,
    _chapter_block_map,
)


def _resolve_books(db, book_arg: str) -> list[tuple[Any, str]]:
    if book_arg in {"", "all"}:
        rows = db.execute(text("select id, title from books order by title")).all()
        return [(r[0], r[1] or "") for r in rows]
    rows = db.execute(
        text("select id, title from books where title ilike :q or id::text = :q"),
        {"q": f"%{book_arg}%"},
    ).all()
    if not rows:
        rows = db.execute(
            text("select id, title from books where id::text like :q"),
            {"q": f"{book_arg}%"},
        ).all()
    return [(r[0], r[1] or "") for r in rows]


def _audit_book(db, book_id: UUID, title: str) -> None:
    settings = get_settings()
    batch = max(1000, int(getattr(settings, "chapter_summary_batch_chars", 0) or 4500))
    max_input = max(500, int(getattr(settings, "summary_max_input_chars", 0) or 8000))

    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc())
        ).all()
    )
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    if not chapters or not blocks:
        print(f"\n[{title[:50]}] no chapters/blocks")
        return

    by_ch = _chapter_block_map(blocks)
    sec_by_ch: dict[UUID, list[str]] = {}
    for sec in db.scalars(
        select(SectionSummary)
        .where(SectionSummary.book_id == book_id)
        .order_by(SectionSummary.order_index.asc())
    ).all():
        if (sec.summary or "").strip() and sec.chapter_id:
            sec_by_ch.setdefault(sec.chapter_id, []).append(sec.summary.strip())

    images = sum(1 for b in blocks if (b.block_type or "").lower() == "image")
    print(f"\n[{title[:50]}] blocks={len(blocks)} images={images} chapters={len(chapters)}")

    content = [
        c
        for c in chapters
        if (c.title or "").strip() not in _SKIP_TITLES and by_ch.get(c.id)
    ]
    print(
        f"  {'level':>5} {'title':<26} {'src':<8} {'parts':>5} {'chars':>7} "
        f"{'batches':>7} {'old_lost':>8} {'summary':>7} {'origin':<12}"
    )
    old_lost_total = 0
    for ch in content:
        secs = sec_by_ch.get(ch.id) or []
        if secs:
            parts = secs
            src = "sections"
        else:
            parts = [w["body"] for w in _build_windows(by_ch.get(ch.id, []))]
            src = "windows"
        parts = [p for p in parts if (p or "").strip()]
        chars = sum(len(p) + 1 for p in parts)
        batches = max(1, -(-chars // batch))
        lost = max(0, chars - max_input)
        old_lost_total += lost
        origin = (ch.summary_meta or {}).get("origin") or "-"
        print(
            f"  {ch.level:>5} {(ch.title or '')[:26]:<26} {src:<8} {len(parts):>5} "
            f"{chars:>7} {batches:>7} {lost:>8} {len(ch.summary or ''):>7} {origin:<12}"
        )

    level2 = [c for c in chapters if (c.level or 0) == 2]
    level2_done = [c for c in level2 if (c.summary or "").strip()]
    book = db.get(Book, book_id)
    ctx = _gather_context(db, book) if book is not None else ""
    section_total = int(
        db.scalar(
            select(func.count())
            .select_from(SectionSummary)
            .where(SectionSummary.book_id == book_id)
        )
        or 0
    )
    print(
        f"  sections={section_total} level2={len(level2)} level2_with_summary={len(level2_done)}"
    )
    print(f"  chapter input over old {max_input}-char cap: {old_lost_total} chars")
    print(f"  overview context={len(ctx)} chars (sent {min(len(ctx), 7000)})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="all", help="title fragment / id prefix / 'all'")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        books = _resolve_books(db, args.book)
        if not books:
            print(f"no book matched {args.book!r}", file=sys.stderr)
            return 2
        for book_id, title in books:
            _audit_book(db, book_id, title)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
