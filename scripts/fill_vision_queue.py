#!/usr/bin/env python3
"""Gradually fill the dedicated Celery ``vision`` queue for all unfinished figures.

Image annotate is separate from parse/DocLayout. Each job runs
``annotate_book_images`` → ``annotate_image_block``, which **always** attaches
page/chapter neighbor context via ``gather_block_context`` (题注、章节、前后文).

Why a filler: dumping every book at once can leave dozens of fat book-jobs
queued. This script watches Redis list length and only enqueues the next batch
when depth is below ``--max-depth``.

Examples::

    # Report missing only
    python scripts/fill_vision_queue.py --dry-run

    # One-shot: fill until queue hits max-depth
    python scripts/fill_vision_queue.py --max-depth 4 --batch-limit 80

    # Keep topping up until backlog is empty (run under nohup / systemd)
    python scripts/fill_vision_queue.py --loop --max-depth 4 --batch-limit 60 --sleep 45

    # Never exit — keep watching for newly parsed books (compose vision-filler)
    python scripts/fill_vision_queue.py --loop --keep-alive --max-depth 3 --batch-limit 80 --sleep 40

Prefer books with more remaining first (default). Pass ``--only BOOK_ID`` to
focus one title.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("fill_vision_queue")


@dataclass
class BookMiss:
    book_id: UUID
    title: str
    images: int
    visioned: int

    @property
    def missing(self) -> int:
        return max(0, self.images - self.visioned)


def _broker_url() -> str:
    from backend.core.config import get_settings

    s = get_settings()
    return (
        getattr(s, "celery_broker_url", None)
        or os.environ.get("CELERY_BROKER_URL")
        or os.environ.get("REDIS_URL")
        or ""
    )


def vision_queue_depth() -> int:
    import redis

    url = _broker_url()
    if not url:
        raise RuntimeError("no celery broker url")
    r = redis.from_url(url)
    return int(r.llen("vision") or 0)


def list_books_missing(db) -> list[BookMiss]:
    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT b.id AS id,
                   COALESCE(b.title, '') AS title,
                   COUNT(*) FILTER (WHERE blk.block_type = 'image') AS images,
                   COUNT(*) FILTER (
                     WHERE blk.block_type = 'image'
                       AND blk.source_metadata ? 'vision'
                       AND (
                         COALESCE(blk.source_metadata->'vision'->>'skipped','false')
                           IN ('true','True')
                         OR COALESCE(blk.source_metadata->'vision'->>'summary','') <> ''
                       )
                   ) AS visioned
            FROM books b
            LEFT JOIN document_blocks blk ON blk.book_id = b.id
            WHERE b.deleted_at IS NULL
              AND coalesce(b.knowledge_meta->>'chapter_split_confirmed','')
                    IN ('true','True')
              AND coalesce(b.knowledge_meta->>'images_extract_confirmed','')
                    IN ('true','True')
            GROUP BY b.id, b.title
            HAVING COUNT(*) FILTER (WHERE blk.block_type = 'image') > 0
            ORDER BY
              (COUNT(*) FILTER (WHERE blk.block_type = 'image')
               - COUNT(*) FILTER (
                     WHERE blk.block_type = 'image'
                       AND blk.source_metadata ? 'vision'
                       AND (
                         COALESCE(blk.source_metadata->'vision'->>'skipped','false')
                           IN ('true','True')
                         OR COALESCE(blk.source_metadata->'vision'->>'summary','') <> ''
                       )
                   )
              ) DESC
            """
        )
    ).fetchall()
    out: list[BookMiss] = []
    for r in rows:
        m = BookMiss(
            book_id=UUID(str(r.id)),
            title=str(r.title or "")[:60],
            images=int(r.images or 0),
            visioned=int(r.visioned or 0),
        )
        if m.missing > 0:
            out.append(m)
    return out


def enqueue_batch(book_id: UUID, *, limit: int, force: bool = False) -> dict[str, Any]:
    from backend.services.vision_queue import enqueue_book_vision_annotate

    q = enqueue_book_vision_annotate(
        book_id,
        tier="batch",
        force=force,
        limit=limit,
        only_missing=True,
    )
    return q or {"status": "disabled"}


def fill_once(
    *,
    max_depth: int,
    batch_limit: int,
    only: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    from backend.core.database import SessionLocal

    depth = vision_queue_depth()
    db = SessionLocal()
    try:
        missing = list_books_missing(db)
    finally:
        db.close()

    if only:
        needle = only.lower().strip()
        missing = [
            m
            for m in missing
            if needle in str(m.book_id).lower() or needle in m.title.lower()
        ]

    total_miss = sum(m.missing for m in missing)
    summary: dict[str, Any] = {
        "queue_depth": depth,
        "max_depth": max_depth,
        "books_with_missing": len(missing),
        "images_missing": total_miss,
        "enqueued": [],
        "skipped_full_queue": depth >= max_depth,
    }
    logger.info(
        "vision queue depth=%s max=%s books_missing=%s images_missing=%s",
        depth,
        max_depth,
        len(missing),
        total_miss,
    )
    if dry_run:
        for m in missing[:30]:
            logger.info(
                "  miss=%4d vis=%4d/%4d  %s  %s",
                m.missing,
                m.visioned,
                m.images,
                str(m.book_id)[:8],
                m.title,
            )
        return summary

    if depth >= max_depth or not missing:
        return summary

    # One book-job per free slot; each job annotates up to batch_limit missing figures.
    slots = max_depth - depth
    for m in missing:
        if slots <= 0:
            break
        # Cap this job to remaining missing so we do not over-claim.
        lim = min(batch_limit, m.missing)
        info = enqueue_batch(m.book_id, limit=lim)
        summary["enqueued"].append(
            {
                "book_id": str(m.book_id),
                "title": m.title,
                "missing": m.missing,
                "limit": lim,
                "celery_task_id": (info or {}).get("celery_task_id"),
            }
        )
        logger.info(
            "enqueued %s miss=%s limit=%s celery=%s | %s",
            str(m.book_id)[:8],
            m.missing,
            lim,
            (info or {}).get("celery_task_id"),
            m.title,
        )
        slots -= 1
        # Next loop tick re-ranks by remaining miss; large books drain over waves.
    summary["queue_depth_after"] = vision_queue_depth()
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--loop", action="store_true", help="Keep topping up until backlog empty")
    ap.add_argument(
        "--keep-alive",
        action="store_true",
        help="With --loop: do not exit when backlog is empty; idle-sleep and recheck",
    )
    ap.add_argument("--max-depth", type=int, default=4, help="Max Celery vision jobs waiting/running")
    ap.add_argument(
        "--batch-limit",
        type=int,
        default=60,
        help="Max images per book job (context always attached per image)",
    )
    ap.add_argument("--sleep", type=float, default=45.0, help="Seconds between loop ticks")
    ap.add_argument(
        "--idle-sleep",
        type=float,
        default=300.0,
        help="Seconds to sleep when backlog empty (only with --keep-alive)",
    )
    ap.add_argument("--only", type=str, default=None, help="Book id prefix or title substring")
    ap.add_argument("--max-rounds", type=int, default=0, help="Stop after N loop rounds (0=unlimited)")
    args = ap.parse_args()

    rounds = 0
    while True:
        rounds += 1
        summary = fill_once(
            max_depth=max(1, args.max_depth),
            batch_limit=max(1, min(args.batch_limit, 800)),
            only=args.only,
            dry_run=args.dry_run,
        )
        if args.dry_run or not args.loop:
            break
        if summary.get("images_missing", 0) <= 0 and not summary.get("enqueued"):
            # Confirm once more after a short wait in case a job just finished.
            time.sleep(min(15.0, args.sleep))
            depth = vision_queue_depth()
            from backend.core.database import SessionLocal

            db = SessionLocal()
            try:
                left = sum(m.missing for m in list_books_missing(db))
            finally:
                db.close()
            if left <= 0 and depth <= 0:
                if args.keep_alive:
                    idle = max(30.0, float(args.idle_sleep))
                    logger.info("backlog cleared — idle %.0fs then recheck", idle)
                    time.sleep(idle)
                    continue
                logger.info("backlog cleared — exiting")
                break
        if args.max_rounds and rounds >= args.max_rounds:
            logger.info("hit max-rounds=%s — exiting", args.max_rounds)
            break
        time.sleep(max(5.0, args.sleep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
