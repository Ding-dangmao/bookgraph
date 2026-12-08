#!/usr/bin/env python3
"""Batch: TOC apply (PDF outline) → hang check → DocLayout → Vision enqueue.

Run inside backend container::

    python scripts/batch_toc_doclayout_vision.py --dry-run
    python scripts/batch_toc_doclayout_vision.py
    python scripts/batch_toc_doclayout_vision.py --only b265e008 --skip-toc

Progress: /tmp/bookgraph_jobs/batch_pipeline.jsonl
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("batch_pipeline")

HARD_SKIP_PREFIXES = {
    "df076c6f",  # 计算机网络样例 — 1 page junk
}
ROOT_HANG_MAX_RATIO = 0.10
OUTLINE_PAGED_MIN = 5
# Prefer host-visible path when mounted; fall back to container /tmp.
PROGRESS_PATH = Path(
    __import__("os").environ.get(
        "BATCH_PROGRESS_PATH", "/tmp/bookgraph_jobs/batch_pipeline.jsonl"
    )
)


@dataclass
class BookPlan:
    book_id: str
    title: str
    action: str  # skip | process
    reasons: list[str] = field(default_factory=list)
    toc_status: str = ""
    chapters: int = 0
    blocks: int = 0
    blocks_on_root: int = 0
    root_ratio: float | None = None
    images: int = 0
    doclayout: int = 0
    visioned: int = 0
    outline_paged: int | None = None
    need_toc: bool = False
    need_dl: bool = False
    need_vis: bool = False
    priority: int = 100


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_progress(row: dict[str, Any]) -> None:
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with PROGRESS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": utcnow(), **row}, ensure_ascii=False) + "\n")


def _short(bid: UUID | str) -> str:
    return str(bid)[:8]


def _count_outline_paged(pdf_bytes: bytes) -> int:
    from backend.services.toc_guide import _entries_from_pdf_outline

    try:
        entries = _entries_from_pdf_outline(pdf_bytes)
    except Exception:
        return -1
    return sum(1 for e in entries if e.pdf_page_start is not None)


def _load_pdf(book) -> bytes:
    from backend.core import minio_client

    if book.file is None:
        raise RuntimeError("no_file")
    resp = minio_client.get_object(book.file.storage_path)
    try:
        raw = resp.read()
    finally:
        resp.close()
        resp.release_conn()
    if not raw:
        raise RuntimeError("empty_file")
    # zip/epub masquerading
    if raw[:2] == b"PK":
        raise RuntimeError("not_pdf_zip")
    from pypdf import PdfReader

    PdfReader(BytesIO(raw))  # validate
    return raw


def _stats_for_book(db, book_id: UUID) -> dict[str, Any]:
    from sqlalchemy import func, select, text

    from backend.core.enums import BlockType
    from backend.models.chapter import Chapter, DocumentBlock

    chapters = int(
        db.scalar(select(func.count()).select_from(Chapter).where(Chapter.book_id == book_id))
        or 0
    )
    blocks = int(
        db.scalar(
            select(func.count()).select_from(DocumentBlock).where(DocumentBlock.book_id == book_id)
        )
        or 0
    )
    root_ids = list(
        db.scalars(
            select(Chapter.id).where(
                Chapter.book_id == book_id,
                Chapter.level == 0,
            )
        ).all()
    )
    on_root = 0
    if root_ids and blocks:
        on_root = int(
            db.scalar(
                select(func.count())
                .select_from(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.chapter_id.in_(root_ids),
                )
            )
            or 0
        )
    images = int(
        db.scalar(
            select(func.count())
            .select_from(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.block_type == BlockType.IMAGE.value,
            )
        )
        or 0
    )
    dl = int(
        db.execute(
            text(
                """
                select count(*) from document_blocks
                where book_id=:b and block_type=:t
                  and coalesce(source_metadata->>'extractor','')='doclayout'
                """
            ),
            {"b": book_id, "t": BlockType.IMAGE.value},
        ).scalar()
        or 0
    )
    vis = int(
        db.execute(
            text(
                """
                select count(*) from document_blocks
                where book_id=:b and block_type=:t
                  and source_metadata->'vision' is not null
                """
            ),
            {"b": book_id, "t": BlockType.IMAGE.value},
        ).scalar()
        or 0
    )
    ratio = (on_root / blocks) if blocks else None
    return {
        "chapters": chapters,
        "blocks": blocks,
        "blocks_on_root": on_root,
        "root_ratio": ratio,
        "images": images,
        "doclayout": dl,
        "visioned": vis,
    }


def _toc_status(book) -> str:
    from backend.services.toc_guide import get_toc_draft, is_toc_guide_applied

    if is_toc_guide_applied(book):
        return "applied"
    try:
        return get_toc_draft(book).status or "none"
    except Exception:
        return "none"


def _latest_parse_task_id(db, book_id: UUID) -> UUID:
    from sqlalchemy import text

    row = db.execute(
        text(
            """
            select id::text from parse_tasks
            where book_id=:b and status='COMPLETED'
            order by updated_at desc nulls last limit 1
            """
        ),
        {"b": book_id},
    ).scalar()
    if row:
        return UUID(row)
    return uuid.uuid4()


def classify_books(db, *, only: set[str] | None = None) -> list[BookPlan]:
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload

    from backend.models.book import Book
    from backend.services.toc_guide import is_toc_guide_applied

    books = list(
        db.scalars(
            select(Book).options(joinedload(Book.file)).where(Book.deleted_at.is_(None))
        ).all()
    )
    plans: list[BookPlan] = []
    for book in books:
        bid = str(book.id)
        short = _short(bid)
        if only and short not in only and bid not in only:
            continue
        st = _stats_for_book(db, book.id)
        toc_st = _toc_status(book)
        plan = BookPlan(
            book_id=bid,
            title=book.title or short,
            action="process",
            toc_status=toc_st,
            **{k: st[k] for k in ("chapters", "blocks", "blocks_on_root", "root_ratio", "images", "doclayout", "visioned")},
        )

        if short in HARD_SKIP_PREFIXES:
            plan.action = "skip"
            plan.reasons.append("hard_skip_sample")
            plans.append(plan)
            continue

        outline_paged: int | None = None
        pdf_err: str | None = None
        try:
            raw = _load_pdf(book)
            outline_paged = _count_outline_paged(raw)
        except Exception as exc:  # noqa: BLE001
            pdf_err = str(exc)[:80]
            outline_paged = -1
        plan.outline_paged = outline_paged

        applied = is_toc_guide_applied(book)
        hang_ok = (
            st["blocks"] == 0
            or st["root_ratio"] is None
            or st["root_ratio"] < ROOT_HANG_MAX_RATIO
        )

        if pdf_err:
            # still allow vision-only if already has doclayout
            if plan.doclayout > 0 and plan.visioned < plan.doclayout:
                plan.need_vis = True
                plan.priority = 5
                plan.reasons.append(f"pdf_err_but_vision:{pdf_err}")
            else:
                plan.action = "skip"
                plan.reasons.append(f"pdf_error:{pdf_err}")
            plans.append(plan)
            continue

        # DocLayout / vision needs (independent of hang for vision-only)
        if plan.doclayout > 0 and plan.images == plan.doclayout:
            plan.need_dl = False
        elif plan.doclayout == 0 or plan.images > plan.doclayout:
            plan.need_dl = True
        plan.need_vis = (
            plan.visioned < plan.doclayout
            if plan.doclayout > 0
            else True  # enqueue after DL
        )

        if not applied:
            if (outline_paged or 0) >= OUTLINE_PAGED_MIN:
                plan.need_toc = True
            elif st["chapters"] <= 1:
                plan.action = "skip"
                plan.reasons.append(
                    f"flat_no_outline outline_paged={outline_paged}"
                )
                plans.append(plan)
                continue
            else:
                plan.action = "skip"
                plan.reasons.append(
                    f"no_outline_keep_heading outline_paged={outline_paged} ch={st['chapters']}"
                )
                plans.append(plan)
                continue

        # Hang quality is advisory: DocLayout figures hang by page_number.
        # Still process DL/VIS when toc is applied; rehang attempted in process_book.
        if applied and not hang_ok:
            plan.reasons.append(
                f"hang_soft root_ratio={st['root_ratio']:.2f}"
            )

        if not plan.need_toc and not plan.need_dl and not (
            plan.doclayout > 0 and plan.visioned < plan.doclayout
        ):
            plan.action = "skip"
            plan.reasons.append("already_complete")
            plans.append(plan)
            continue

        # Fix need_vis when dl already done
        if plan.doclayout > 0:
            plan.need_vis = plan.visioned < plan.doclayout

        if applied and (plan.need_dl or plan.need_vis):
            plan.priority = 1
        elif st["chapters"] <= 1 and plan.need_toc:
            plan.priority = 2
        else:
            plan.priority = 3
        plans.append(plan)

    plans.sort(key=lambda p: (p.priority, p.title))
    return plans


def run_toc(db, book_id: UUID) -> dict[str, Any]:
    from backend.services.toc_guide import analyze_toc, apply_toc, get_toc_draft

    draft = analyze_toc(db, book_id, "auto")
    meta = draft.meta or {}
    outline_paged = int(meta.get("outline_paged") or 0)
    source = meta.get("toc_source")
    if outline_paged < OUTLINE_PAGED_MIN and source not in {"pdf_outline", "body_patterns"}:
        # body_patterns also OK if enough paged entries
        paged = sum(1 for e in draft.entries if e.pdf_page_start is not None)
        if paged < OUTLINE_PAGED_MIN:
            return {
                "ok": False,
                "error": "insufficient_paged_entries",
                "outline_paged": outline_paged,
                "source": source,
                "entries": len(draft.entries),
            }
    result = apply_toc(db, book_id)
    applied = result.model_dump(mode="json") if hasattr(result, "model_dump") else {"raw": str(result)}
    return {
        "ok": True,
        "source": source,
        "outline_paged": outline_paged,
        "entry_count": len(draft.entries),
        "applied": applied,
    }


def _pdf_page_count(pdf_bytes: bytes) -> int:
    from pypdf import PdfReader

    return len(PdfReader(BytesIO(pdf_bytes)).pages)


def run_doclayout(db, book, *, chunk_pages: int = 40) -> dict[str, Any]:
    """Extract in page chunks (avoids crashing DocLayout on huge base64 responses)."""
    from backend.services.doclayout_captions import enrich_doclayout_figure_names_from_parse
    from backend.services.doclayout_client import extract_figures_from_pdf
    from backend.services.doclayout_persist import replace_book_images_with_doclayout

    raw = _load_pdf(book)
    n_pages = _pdf_page_count(raw)
    parse_task_id = _latest_parse_task_id(db, book.id)
    fname = (book.file.filename if book.file else None) or "book.pdf"
    items: list[dict[str, Any]] = []
    chunks_ok = 0
    chunk_errors: list[str] = []
    step = max(1, int(chunk_pages))
    for start in range(1, n_pages + 1, step):
        end = min(n_pages, start + step - 1)
        logger.info(
            "DocLayout chunk %s pages %s-%s/%s",
            _short(book.id),
            start,
            end,
            n_pages,
        )
        part = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                # brief health wait / backoff if server restarted
                import time

                import httpx

                from backend.core.config import get_settings

                base = get_settings().doclayout_base_url.rstrip("/")
                for _ in range(10):
                    try:
                        if httpx.get(base + "/health", timeout=2.0).status_code < 500:
                            break
                    except Exception:
                        time.sleep(1.0)
                part = extract_figures_from_pdf(
                    raw,
                    filename=fname,
                    book_id=str(book.id),
                    book_title=book.title or "",
                    start_page=start,
                    end_page=end,
                    ocr=False,
                )
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                logger.warning(
                    "DocLayout chunk failed %s-%s attempt=%s: %s",
                    start,
                    end,
                    attempt + 1,
                    exc,
                )
                import time

                time.sleep(2.0 * (attempt + 1))
        if last_exc is not None or part is None:
            chunk_errors.append(f"{start}-{end}:{last_exc}"[:240])
            continue
        if not isinstance(part, dict) or not part.get("ok"):
            chunk_errors.append(f"{start}-{end}:bad_payload")
            continue
        part_items = part.get("items") or []
        if isinstance(part_items, list):
            items.extend(part_items)
        chunks_ok += 1

    if chunks_ok == 0:
        raise RuntimeError(
            "doclayout all chunks failed: " + "; ".join(chunk_errors[:5])
        )

    payload = {
        "ok": True,
        "count": len(items),
        "items": items,
        "pages": [1, n_pages],
        "chunk_pages": step,
        "chunks_ok": chunks_ok,
        "chunk_errors": chunk_errors[:20],
    }
    stats = replace_book_images_with_doclayout(
        db,
        book_id=book.id,
        parse_task_id=parse_task_id,
        pdf_bytes=raw,
        filename=fname,
        book_title=book.title or "",
        prefetched=payload,
    )
    cap = enrich_doclayout_figure_names_from_parse(db, book.id)
    return {
        "ok": True,
        "doclayout": stats,
        "caption_enrich": cap,
        "parse_task_id": str(parse_task_id),
        "pages": n_pages,
        "chunks_ok": chunks_ok,
        "figures": len(items),
        "chunk_errors": chunk_errors[:20],
    }


def run_vision(book_id: UUID, *, limit: int = 500) -> dict[str, Any]:
    from backend.services.vision_queue import enqueue_book_vision_annotate

    q = enqueue_book_vision_annotate(
        book_id,
        tier="batch",
        force=False,
        limit=limit,
        only_missing=True,
    )
    return q or {"status": "disabled"}


def process_book(db, plan: BookPlan, *, skip_toc: bool, skip_dl: bool, skip_vis: bool, vision_limit: int) -> dict[str, Any]:
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload

    from backend.models.book import Book
    from backend.services.toc_guide import is_toc_guide_applied

    book = db.scalar(
        select(Book).options(joinedload(Book.file)).where(Book.id == plan.book_id)
    )
    assert book is not None
    out: dict[str, Any] = {"book_id": plan.book_id, "title": plan.title, "steps": {}}

    if plan.need_toc and not skip_toc:
        logger.info("TOC %s %s", _short(plan.book_id), plan.title[:40])
        try:
            toc_out = run_toc(db, book.id)
            out["steps"]["toc"] = toc_out
            if not toc_out.get("ok"):
                out["status"] = "toc_failed"
                return out
            db.refresh(book)
        except Exception as exc:  # noqa: BLE001
            out["steps"]["toc"] = {"ok": False, "error": str(exc)[:500]}
            out["status"] = "toc_failed"
            return out

    # hang check
    st = _stats_for_book(db, book.id)
    out["steps"]["hang"] = {
        "root_ratio": st["root_ratio"],
        "blocks": st["blocks"],
        "blocks_on_root": st["blocks_on_root"],
    }
    hang_ok = (
        st["blocks"] == 0
        or st["root_ratio"] is None
        or st["root_ratio"] < ROOT_HANG_MAX_RATIO
    )
    vision_only = (
        st["doclayout"] > 0
        and st["images"] == st["doclayout"]
        and st["visioned"] < st["doclayout"]
        and not plan.need_dl
    )
    if is_toc_guide_applied(book) and st["blocks"] > 0 and not hang_ok:
        # Soft-rehang then continue if vision-only; else fail.
        try:
            from backend.services.toc_guide import get_toc_draft, reassign_blocks_to_toc_tree

            draft = get_toc_draft(book)
            n = reassign_blocks_to_toc_tree(db, book.id, offset=draft.offset)
            db.commit()
            st = _stats_for_book(db, book.id)
            out["steps"]["rehang"] = {"reassigned": n, "root_ratio": st["root_ratio"]}
            hang_ok = (
                st["blocks"] == 0
                or st["root_ratio"] is None
                or st["root_ratio"] < ROOT_HANG_MAX_RATIO
            )
        except Exception as exc:  # noqa: BLE001
            out["steps"]["rehang"] = {"ok": False, "error": str(exc)[:300]}
        if not hang_ok and not vision_only:
            out["steps"]["hang"]["soft_fail"] = True
            # continue — DocLayout / vision still useful

    # refresh need_dl after toc
    need_dl = plan.need_dl or (
        st["doclayout"] == 0 and not skip_dl
    )
    # Recompute from fresh stats
    if st["doclayout"] == 0:
        need_dl = not skip_dl
    elif st["images"] > st["doclayout"]:
        need_dl = not skip_dl
    else:
        need_dl = False

    if need_dl and not skip_dl:
        logger.info("DocLayout %s %s", _short(plan.book_id), plan.title[:40])
        try:
            dl_out = run_doclayout(db, book)
            out["steps"]["doclayout"] = dl_out
            st = _stats_for_book(db, book.id)
        except Exception as exc:  # noqa: BLE001
            out["steps"]["doclayout"] = {
                "ok": False,
                "error": str(exc)[:800],
                "trace": traceback.format_exc()[-1500:],
            }
            out["status"] = "doclayout_failed"
            return out

    need_vis = (st["doclayout"] > 0 and st["visioned"] < st["doclayout"]) or (
        plan.need_vis and st["doclayout"] > 0
    )
    if need_vis and not skip_vis:
        logger.info("Vision enqueue %s dl=%s vis=%s", _short(plan.book_id), st["doclayout"], st["visioned"])
        try:
            out["steps"]["vision"] = run_vision(book.id, limit=vision_limit)
        except Exception as exc:  # noqa: BLE001
            out["steps"]["vision"] = {"ok": False, "error": str(exc)[:500]}
            out["status"] = "vision_failed"
            return out

    out["status"] = "ok"
    out["final"] = _stats_for_book(db, book.id)
    return out


def print_plan_table(plans: list[BookPlan]) -> None:
    print(
        f"{'pri':>3} {'id':8} {'act':7} {'toc':8} {'ch':4} {'root%':6} "
        f"{'img':4} {'dl':4} {'vis':4} {'outl':5} flags  title"
    )
    for p in plans:
        rr = f"{100 * p.root_ratio:.0f}%" if p.root_ratio is not None else "-"
        flags = []
        if p.need_toc:
            flags.append("TOC")
        if p.need_dl:
            flags.append("DL")
        if p.need_vis:
            flags.append("VIS")
        print(
            f"{p.priority:3} {_short(p.book_id):8} {p.action:7} {p.toc_status:8} "
            f"{p.chapters:4} {rr:6} {p.images:4} {p.doclayout:4} {p.visioned:4} "
            f"{str(p.outline_paged):5} {','.join(flags) or '-':8} {p.title[:36]}"
        )
        if p.reasons:
            print(f"         reasons: {'; '.join(p.reasons)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", action="append", default=[], help="book id prefix(es)")
    ap.add_argument("--skip-toc", action="store_true")
    ap.add_argument("--skip-dl", action="store_true")
    ap.add_argument("--skip-vis", action="store_true")
    ap.add_argument("--vision-limit", type=int, default=500)
    ap.add_argument("--limit-books", type=int, default=0, help="max process books (0=all)")
    args = ap.parse_args()

    # Ensure /app on path when run as script
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    from backend.core.database import SessionLocal

    only = {x.strip().lower() for x in args.only if x.strip()} or None
    db = SessionLocal()
    try:
        plans = classify_books(db, only=only)
        print_plan_table(plans)
        summary = {
            "total": len(plans),
            "process": sum(1 for p in plans if p.action == "process"),
            "skip": sum(1 for p in plans if p.action == "skip"),
            "need_toc": sum(1 for p in plans if p.need_toc),
            "need_dl": sum(1 for p in plans if p.need_dl),
            "need_vis": sum(1 for p in plans if p.need_vis),
        }
        print("SUMMARY", json.dumps(summary, ensure_ascii=False))
        log_progress({"event": "classify", "summary": summary, "plans": [asdict(p) for p in plans]})

        if args.dry_run:
            return 0

        to_run = [p for p in plans if p.action == "process"]
        if args.limit_books > 0:
            to_run = to_run[: args.limit_books]

        for i, plan in enumerate(to_run, 1):
            logger.info("[%s/%s] START %s %s", i, len(to_run), _short(plan.book_id), plan.title[:50])
            try:
                result = process_book(
                    db,
                    plan,
                    skip_toc=args.skip_toc,
                    skip_dl=args.skip_dl,
                    skip_vis=args.skip_vis,
                    vision_limit=args.vision_limit,
                )
            except Exception as exc:  # noqa: BLE001
                result = {
                    "book_id": plan.book_id,
                    "title": plan.title,
                    "status": "error",
                    "error": str(exc)[:800],
                    "trace": traceback.format_exc()[-2000:],
                }
                db.rollback()
            log_progress({"event": "book_done", **result})
            logger.info(
                "[%s/%s] DONE status=%s %s",
                i,
                len(to_run),
                result.get("status"),
                _short(plan.book_id),
            )

        # final report
        skips = [asdict(p) for p in plans if p.action == "skip"]
        report = {"event": "finished", "skips": skips, "processed": len(to_run)}
        log_progress(report)
        print("SKIPS", len(skips))
        for p in plans:
            if p.action == "skip":
                print(f"  skip {_short(p.book_id)} {p.title[:40]} :: {'; '.join(p.reasons)}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
