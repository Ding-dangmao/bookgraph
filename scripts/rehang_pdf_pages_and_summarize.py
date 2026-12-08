#!/usr/bin/env python3
"""Re-hang all blocks by PDF display page + queue section summarize for TOC-applied books.

    python scripts/rehang_pdf_pages_and_summarize.py
    python scripts/rehang_pdf_pages_and_summarize.py --only d9bff18a
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from uuid import UUID

root = Path(__file__).resolve().parents[1]
if str(root) not in sys.path:
    sys.path.insert(0, str(root))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--no-summarize", action="store_true")
    args = ap.parse_args()
    only = {x.strip().lower() for x in args.only if x.strip()} or None

    from sqlalchemy import select, text
    from sqlalchemy.orm import joinedload

    from backend.core.database import SessionLocal
    from backend.models.book import Book
    from backend.services.toc_guide import get_toc_draft, is_toc_guide_applied, reassign_blocks_to_toc_tree

    db = SessionLocal()
    try:
        books = list(
            db.scalars(select(Book).options(joinedload(Book.file)).where(Book.deleted_at.is_(None))).all()
        )
        for book in books:
            if only and str(book.id)[:8] not in only and str(book.id) not in only:
                continue
            if not is_toc_guide_applied(book):
                continue
            draft = get_toc_draft(book)
            n = reassign_blocks_to_toc_tree(db, book.id, offset=draft.offset)
            db.commit()
            ss = db.execute(
                text("select count(*) from section_summaries where book_id=:b"),
                {"b": book.id},
            ).scalar()
            print(
                f"rehang {str(book.id)[:8]} blocks_changed={n} "
                f"section_summaries={ss} {book.title[:36]}"
            )
            if args.no_summarize:
                continue
            if int(ss or 0) > 0:
                # still refresh after multi-chapter hang
                pass
            try:
                from backend.tasks.summarize import summarize_book_task

                r = summarize_book_task.delay(
                    str(book.id),
                    True,   # sections
                    False,  # entities
                    True,   # chapters
                    True,   # force
                    False,  # reindex
                    False,
                )
                print(f"  summarize queued {r.id}")
            except Exception as exc:  # noqa: BLE001
                print(f"  summarize queue failed: {exc}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
