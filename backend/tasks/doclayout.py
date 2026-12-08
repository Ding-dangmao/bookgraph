"""Celery: DocLayout-YOLO figure extract — runs in parallel with MinerU parse."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.orm.attributes import flag_modified

from backend.core.database import SessionLocal
from backend.core.config import get_settings
from backend.models.book import Book
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _patch_doclayout_meta(db, book: Book, patch: dict) -> None:
    meta = dict(book.knowledge_meta or {})
    cur = dict(meta.get("doclayout") or {})
    cur.update(patch)
    cur["updated_at"] = datetime.now(timezone.utc).isoformat()
    meta["doclayout"] = cur
    book.knowledge_meta = meta
    db.add(book)
    try:
        flag_modified(book, "knowledge_meta")
    except Exception:  # noqa: BLE001
        pass
    db.commit()


@celery_app.task(name="bookgraph.extract_book_images", bind=True)
def extract_book_images_task(
    self,
    book_id: str,
    parse_task_id: str | None = None,
) -> dict:
    """Extract figures via DocLayout; persist every N images (default 10)."""
    from backend.core import minio_client
    from backend.core.enums import ParseStatus
    from backend.services.doclayout_captions import enrich_doclayout_figure_names_from_parse
    from backend.services.doclayout_persist import extract_and_persist_doclayout_chunked
    from backend.services.images_gate import mark_awaiting_images_confirm
    from backend.services.parse import get_active_book

    settings = get_settings()
    if not settings.doclayout_enabled or not settings.doclayout_replace_mineru_images:
        return {"ok": False, "skipped": True, "reason": "doclayout_disabled"}

    db = SessionLocal()
    try:
        book = get_active_book(db, UUID(book_id))
        if book.file is None or not book.file.storage_path:
            return {"ok": False, "error": "no_file"}

        _patch_doclayout_meta(
            db,
            book,
            {
                "status": "running",
                "celery_task_id": getattr(self.request, "id", None),
                "parse_task_id": parse_task_id,
                "error": None,
            },
        )

        resp = minio_client.get_object(book.file.storage_path)
        try:
            pdf_bytes = resp.read()
        finally:
            resp.close()
            resp.release_conn()

        safe_name = (book.file.filename or "book.pdf").replace("/", "_")
        task_id = UUID(parse_task_id) if parse_task_id else UUID(book_id)

        stats = extract_and_persist_doclayout_chunked(
            db,
            book_id=UUID(book_id),
            parse_task_id=task_id,
            pdf_bytes=pdf_bytes,
            filename=safe_name,
            book_title=book.title or "",
            chunk_pages=int(getattr(settings, "doclayout_chunk_pages", 40) or 40),
            commit_every=int(getattr(settings, "doclayout_persist_batch", 10) or 10),
            clear_existing=True,
        )

        # Caption enrich when text parse already produced CAPTION/OCR blocks.
        cap_stats = None
        book2 = get_active_book(db, UUID(book_id))
        if book2.parse_status == ParseStatus.PARSED.value:
            try:
                cap_stats = enrich_doclayout_figure_names_from_parse(db, UUID(book_id))
            except Exception as exc:  # noqa: BLE001
                logger.warning("caption enrich after doclayout failed: %s", exc)
                cap_stats = {"ok": False, "error": str(exc)[:300]}

        _patch_doclayout_meta(
            db,
            book2,
            {
                "status": "done",
                "stats": {**stats, "caption_enrich": cap_stats},
                "error": None,
            },
        )

        # Ready for human image confirm → Vision (parse may still be finishing).
        try:
            mark_awaiting_images_confirm(db, UUID(book_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("mark awaiting images confirm failed: %s", exc)

        return {"ok": True, "stats": stats, "caption_enrich": cap_stats}
    except Exception as exc:  # noqa: BLE001
        logger.exception("extract_book_images failed book=%s", book_id)
        try:
            db.rollback()
            book = db.get(Book, UUID(book_id))
            if book is not None:
                _patch_doclayout_meta(
                    db,
                    book,
                    {"status": "failed", "error": str(exc)[:500]},
                )
        except Exception:
            pass
        return {"ok": False, "error": str(exc)[:500]}
    finally:
        db.close()


__all__ = ["extract_book_images_task"]
