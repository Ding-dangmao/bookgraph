#!/usr/bin/env python3
"""Force DocLayout re-extract for one book (ignores existing doclayout images)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from uuid import UUID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("force_doclayout")


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: force_doclayout_one.py <book_id> [chunk_pages]", file=sys.stderr)
        return 2
    book_id = UUID(sys.argv[1])
    chunk_pages = int(sys.argv[2]) if len(sys.argv) > 2 else 40

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    # Prefer sibling batch helpers when present in image/workdir.
    scripts_dir = Path(__file__).resolve().parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))

    from sqlalchemy import select
    from sqlalchemy.orm import joinedload

    from backend.core.config import get_settings
    from backend.core.database import SessionLocal
    from backend.models.book import Book

    import batch_toc_doclayout_vision as batch

    settings = get_settings()
    logger.info(
        "DocLayout base=%s enabled=%s book=%s chunk_pages=%s",
        settings.doclayout_base_url,
        settings.doclayout_enabled,
        book_id,
        chunk_pages,
    )
    if not settings.doclayout_enabled:
        logger.error("DOCLAYOUT_ENABLED=false")
        return 1

    db = SessionLocal()
    try:
        book = db.scalar(
            select(Book).options(joinedload(Book.file)).where(Book.id == book_id)
        )
        if book is None:
            logger.error("book not found")
            return 1
        before = batch._stats_for_book(db, book.id)
        logger.info("BEFORE %s", json.dumps(before, ensure_ascii=False))
        out = batch.run_doclayout(db, book, chunk_pages=chunk_pages)
        after = batch._stats_for_book(db, book.id)
        result = {"ok": True, "title": book.title, "result": out, "after": after}
        print(json.dumps(result, ensure_ascii=False, default=str))
        logger.info("AFTER %s", json.dumps(after, ensure_ascii=False))
        return 0
    except Exception as exc:
        logger.exception("failed: %s", exc)
        db.rollback()
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
