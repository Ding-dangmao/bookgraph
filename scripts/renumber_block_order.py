#!/usr/bin/env python3
"""Renumber document_blocks.order_index into true page reading order.

DocLayout appends every figure past the last body block, so figures (and the
section windows that contain them) land at the end of the book instead of on
their page. Both new parses and existing data need this.

    python scripts/renumber_block_order.py --book pathology --dry-run
    python scripts/renumber_block_order.py --book pathology --apply

Default is dry-run. ``--apply`` rewrites order_index to a dense 0..n-1 range.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from sqlalchemy import select, text

from backend.core.database import SessionLocal
from backend.models.chapter import DocumentBlock
from backend.services.document import ordered_blocks_by_page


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", default="all", help="title fragment / id prefix / 'all'")
    ap.add_argument("--apply", action="store_true", help="write changes")
    ap.add_argument("--dry-run", action="store_true", help="report only (default)")
    ap.add_argument("--show", type=int, default=5, help="sample moves to print")
    args = ap.parse_args()
    apply_changes = args.apply and not args.dry_run

    db = SessionLocal()
    try:
        books = _resolve_books(db, args.book)
        if not books:
            print(f"no book matched {args.book!r}", file=sys.stderr)
            return 2

        total_books = total_changed = 0
        for book_id, title in books:
            blocks = list(
                db.scalars(
                    select(DocumentBlock)
                    .where(DocumentBlock.book_id == book_id)
                    .order_by(DocumentBlock.order_index.asc())
                ).all()
            )
            if not blocks:
                continue
            ordered = ordered_blocks_by_page(blocks)
            changes = [
                (idx, b) for idx, b in enumerate(ordered) if b.order_index != idx
            ]
            images = sum(1 for b in blocks if (b.block_type or "").lower() == "image")
            if not changes:
                continue
            total_books += 1
            total_changed += len(changes)
            print(
                f"\n[{title[:44]}] blocks={len(blocks)} images={images} "
                f"moves={len(changes)}"
            )
            for idx, b in changes[: max(0, args.show)]:
                print(
                    f"    {b.order_index:>6} -> {idx:>6}  {(b.block_type or '?'):<9} "
                    f"p.{b.page_number}  {(b.content or '')[:38]!r}"
                )
            if apply_changes:
                for idx, block in enumerate(ordered):
                    if block.order_index != idx:
                        block.order_index = idx
                        db.add(block)
                db.commit()

        mode = "APPLIED" if apply_changes else "DRY-RUN"
        print(f"\n{mode}: books_changed={total_books} blocks_moved={total_changed}")
        if not apply_changes and total_changed:
            print("re-run with --apply to write changes")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
