#!/usr/bin/env python3
"""Backfill PUA glyph digits in already-persisted document_blocks.

Font subsets without a ToUnicode map store digits as U+F356-U+F35F. Run this
once per affected book so existing text becomes number-readable.

    python scripts/backfill_pua_digits.py --book pathology --dry-run
    python scripts/backfill_pua_digits.py --book pathology --apply

Blocks whose PUA code points are outside the known digit range (e.g. symbol
subsets) are reported and left untouched.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from sqlalchemy import select, text

from backend.core.database import SessionLocal
from backend.models.chapter import DocumentBlock
from backend.services.text_normalize import has_pua, repair_pua_digits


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
    args = ap.parse_args()
    apply_changes = args.apply and not args.dry_run

    db = SessionLocal()
    try:
        books = _resolve_books(db, args.book)
        if not books:
            print(f"no book matched {args.book!r}", file=sys.stderr)
            return 2

        grand_changed = grand_blocks = 0
        for book_id, title in books:
            blocks = list(
                db.scalars(
                    select(DocumentBlock)
                    .where(DocumentBlock.book_id == book_id)
                    .order_by(DocumentBlock.order_index.asc())
                ).all()
            )
            changed = 0
            residual = 0
            samples: list[str] = []
            for block in blocks:
                content = block.content or ""
                if not content:
                    continue
                fixed = repair_pua_digits(content)
                if fixed == content:
                    continue
                if has_pua(fixed):
                    residual += 1
                changed += 1
                if len(samples) < 2:
                    samples.append(f"{content[:70]!r} -> {fixed[:70]!r}")
                if apply_changes:
                    block.content = fixed
                    db.add(block)
            if changed:
                print(f"\n[{title[:40]}] blocks={len(blocks)} changed={changed} residual_pua={residual}")
                for s in samples:
                    print("   ", s)
            if apply_changes and changed:
                db.commit()
            grand_changed += changed
            grand_blocks += len(blocks)

        mode = "APPLIED" if apply_changes else "DRY-RUN"
        print(f"\n{mode}: books={len(books)} blocks={grand_blocks} rewritten={grand_changed}")
        if not apply_changes and grand_changed:
            print("re-run with --apply to write changes")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
