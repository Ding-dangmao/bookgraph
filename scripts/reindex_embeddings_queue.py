#!/usr/bin/env python3
"""Queue full-library embedding rebuild against the current TEI model.

Tracks per-book status in a JSON progress file:
  pending | queued | done | error

Examples::

    # Status only
    python scripts/reindex_embeddings_queue.py --status

    # Enqueue books not yet on current model
    python scripts/reindex_embeddings_queue.py --enqueue

    # Loop: refresh done marks from DB + print ETA
    python scripts/reindex_embeddings_queue.py --loop --sleep 30
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("reindex_embeddings")

DEFAULT_PROGRESS = ROOT / "data" / "embedding_reindex_progress.json"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _progress_path(path: str | None) -> Path:
    return Path(path) if path else DEFAULT_PROGRESS


def load_progress(path: Path) -> dict[str, Any]:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "model": "",
        "updated_at": None,
        "started_at": None,
        "books": {},
    }


def save_progress(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = _utcnow()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def list_books(db) -> list[dict[str, Any]]:
    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT b.id::text AS id,
                   COALESCE(b.title, '') AS title,
                   (
                     SELECT COUNT(*) FROM document_blocks d
                     WHERE d.book_id = b.id
                       AND (
                         (d.block_type IN ('paragraph','heading','list','code')
                          AND length(trim(coalesce(d.content,''))) >= 20)
                         OR (
                           lower(d.block_type) = 'image'
                           AND coalesce(d.source_metadata->'vision'->>'summary','') <> ''
                           AND coalesce(d.source_metadata->'vision'->>'skipped','false')
                               NOT IN ('true','True')
                         )
                       )
                   ) AS approx_blocks,
                   (
                     SELECT COUNT(*) FROM section_summaries s WHERE s.book_id = b.id
                   ) AS section_summaries,
                   (
                     SELECT COUNT(*) FROM chapters c
                     WHERE c.book_id = b.id AND length(trim(coalesce(c.summary,''))) > 0
                   ) AS chapter_summaries,
                   (
                     SELECT COUNT(*) FROM embedding_chunks ec WHERE ec.book_id = b.id
                   ) AS chunks_any,
                   (
                     SELECT COUNT(*) FROM embedding_chunks ec
                     WHERE ec.book_id = b.id AND ec.model = :model
                   ) AS chunks_new
            FROM books b
            WHERE b.deleted_at IS NULL
              AND coalesce(b.knowledge_meta->>'chapter_split_confirmed','')
                    IN ('true','True')
            ORDER BY approx_blocks DESC, title
            """
        ),
        {"model": _current_model()},
    ).mappings().all()
    return [dict(r) for r in rows]


def _current_model() -> str:
    from backend.core.config import get_settings

    return get_settings().embedding_model


def refresh_done(progress: dict[str, Any], books: list[dict[str, Any]]) -> None:
    model = _current_model()
    progress["model"] = model
    for b in books:
        bid = b["id"]
        entry = progress["books"].setdefault(
            bid,
            {
                "title": b["title"],
                "status": "pending",
                "approx_blocks": int(b["approx_blocks"]),
                "celery_task_id": None,
                "error": None,
                "chunks_new": 0,
                "queued_at": None,
                "done_at": None,
            },
        )
        entry["title"] = b["title"]
        entry["approx_blocks"] = int(b["approx_blocks"])
        entry["chunks_new"] = int(b["chunks_new"])
        entry["chunks_any"] = int(b["chunks_any"])
        # Mark done when new-model vectors exist (and preferably non-zero indexable).
        if int(b["chunks_new"]) > 0 and int(b["chunks_any"]) == int(b["chunks_new"]):
            if entry.get("status") != "done":
                entry["status"] = "done"
                entry["done_at"] = entry.get("done_at") or _utcnow()
                entry["error"] = None
        elif int(b["chunks_new"]) > 0 and entry.get("status") == "queued":
            # Partial write in progress — keep queued/running semantics.
            entry["status"] = "running"
        elif entry.get("status") in ("done",) and int(b["chunks_new"]) == 0:
            entry["status"] = "pending"
            entry["done_at"] = None


def enqueue_pending(
    progress: dict[str, Any],
    books: list[dict[str, Any]],
    *,
    only: set[str] | None = None,
    force: bool = False,
) -> int:
    from backend.tasks.embeddings import index_embeddings

    n = 0
    for b in books:
        bid = b["id"]
        if only and bid not in only and bid[:8] not in only:
            continue
        entry = progress["books"][bid]
        if not force and entry.get("status") in ("done", "queued", "running"):
            continue
        if not force and int(b["chunks_new"]) > 0 and int(b["chunks_any"]) == int(b["chunks_new"]):
            entry["status"] = "done"
            continue
        async_result = index_embeddings.delay(bid, True)
        entry["status"] = "queued"
        entry["celery_task_id"] = async_result.id
        entry["queued_at"] = _utcnow()
        entry["error"] = None
        entry["done_at"] = None
        n += 1
        logger.info(
            "queued %s blocks≈%s task=%s | %s",
            bid[:8],
            entry["approx_blocks"],
            async_result.id[:8],
            (entry["title"] or "")[:40],
        )
    if n and not progress.get("started_at"):
        progress["started_at"] = _utcnow()
    return n


def summarize(progress: dict[str, Any], books: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"pending": 0, "queued": 0, "running": 0, "done": 0, "error": 0}
    blocks_left = 0
    blocks_done = 0
    for b in books:
        st = progress["books"].get(b["id"], {}).get("status", "pending")
        counts[st] = counts.get(st, 0) + 1
        ab = int(b["approx_blocks"])
        if st == "done":
            blocks_done += ab
        else:
            blocks_left += ab
    # ~100 chunks/s TEI + IO overhead → use 40 chunks/s wall conservative
    eta_sec = int(blocks_left / 40) if blocks_left else 0
    return {
        "model": progress.get("model") or _current_model(),
        "books_total": len(books),
        "counts": counts,
        "approx_blocks_done": blocks_done,
        "approx_blocks_left": blocks_left,
        "eta_sec_conservative": eta_sec,
        "eta_human": _fmt_eta(eta_sec),
        "started_at": progress.get("started_at"),
        "updated_at": progress.get("updated_at"),
    }


def _fmt_eta(sec: int) -> str:
    if sec <= 0:
        return "0m"
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h{m:02d}m"
    return f"{m}m{s:02d}s"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--progress-file", default=str(DEFAULT_PROGRESS))
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--enqueue", action="store_true")
    ap.add_argument("--force", action="store_true", help="re-queue even if done/queued")
    ap.add_argument("--only", action="append", default=[], help="book uuid or 8-char prefix")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--sleep", type=int, default=30)
    args = ap.parse_args()

    from backend.core.database import SessionLocal
    from backend.services.embedding_client import embedding_health

    path = _progress_path(args.progress_file)
    progress = load_progress(path)

    if not embedding_health():
        raise SystemExit("embedding service unavailable")

    def once(do_enqueue: bool) -> dict[str, Any]:
        db = SessionLocal()
        try:
            books = list_books(db)
        finally:
            db.close()
        refresh_done(progress, books)
        queued = 0
        if do_enqueue:
            only = set(args.only) if args.only else None
            queued = enqueue_pending(progress, books, only=only, force=args.force)
        save_progress(path, progress)
        summary = summarize(progress, books)
        summary["just_queued"] = queued
        summary["progress_file"] = str(path)
        return summary

    if args.loop:
        first = True
        while True:
            summary = once(do_enqueue=args.enqueue and first)
            first = False
            logger.info(
                "model=%s done=%s/%s queued=%s running=%s pending=%s left_blocks≈%s eta≈%s",
                summary["model"],
                summary["counts"].get("done", 0),
                summary["books_total"],
                summary["counts"].get("queued", 0),
                summary["counts"].get("running", 0),
                summary["counts"].get("pending", 0),
                summary["approx_blocks_left"],
                summary["eta_human"],
            )
            if summary["counts"].get("done", 0) >= summary["books_total"] and summary[
                "counts"
            ].get("queued", 0) + summary["counts"].get("running", 0) == 0:
                logger.info("all books done")
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                break
            time.sleep(max(5, args.sleep))
        return

    summary = once(do_enqueue=args.enqueue)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    # Also print compact per-book table
    for bid, entry in sorted(
        progress["books"].items(),
        key=lambda kv: (-int(kv[1].get("approx_blocks") or 0), kv[0]),
    ):
        print(
            f"{entry.get('status','?'):8s} new={int(entry.get('chunks_new') or 0):6d} "
            f"blk≈{int(entry.get('approx_blocks') or 0):6d} {bid[:8]} | "
            f"{(entry.get('title') or '')[:48]}"
        )


if __name__ == "__main__":
    main()
