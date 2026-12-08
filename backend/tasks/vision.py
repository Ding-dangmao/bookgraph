"""Celery tasks: vision annotate book figures via local VLM."""

from __future__ import annotations

from uuid import UUID

from backend.core.database import SessionLocal
from backend.services.vision_annotate import annotate_book_images, annotate_image_block
from backend.workers.celery_app import celery_app


@celery_app.task(name="bookgraph.annotate_book_images", bind=True)
def annotate_book_images_task(
    self,
    book_id: str,
    tier: str = "batch",
    force: bool = False,
    limit: int = 200,
    chapter_ids: list[str] | None = None,
    only_missing: bool = True,
) -> dict:
    db = SessionLocal()
    try:
        from backend.services.chapter_gate import (
            ChapterSplitUnconfirmedError,
            require_book_chapter_confirmed,
        )
        from backend.services.images_gate import (
            ImagesExtractUnconfirmedError,
            require_book_images_confirmed,
        )

        try:
            require_book_chapter_confirmed(db, book_id, action="视觉批注")
            require_book_images_confirmed(db, book_id, action="视觉批注")
        except ChapterSplitUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_chapter_confirm",
                "error": str(exc)[:500],
            }
        except ImagesExtractUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_images_confirm",
                "error": str(exc)[:500],
            }
        except LookupError as exc:
            return {"ok": False, "error": str(exc)[:500]}

        chapters = [UUID(x) for x in (chapter_ids or [])] or None
        stats = annotate_book_images(
            db,
            UUID(book_id),
            tier="complex" if tier == "complex" else "batch",  # type: ignore[arg-type]
            force=force,
            limit=limit,
            chapter_ids=chapters,
            only_missing=only_missing,
        )
        return {"ok": True, "stats": stats}
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return {"ok": False, "error": str(exc)[:500]}
    finally:
        db.close()


@celery_app.task(name="bookgraph.annotate_image_block", bind=True)
def annotate_image_block_task(
    self,
    book_id: str,
    block_id: str,
    tier: str = "batch",
    force: bool = False,
) -> dict:
    db = SessionLocal()
    use_tier = "complex" if tier == "complex" else "batch"
    try:
        from backend.services.chapter_gate import (
            ChapterSplitUnconfirmedError,
            require_book_chapter_confirmed,
        )
        from backend.services.images_gate import (
            ImagesExtractUnconfirmedError,
            require_book_images_confirmed,
        )

        try:
            require_book_chapter_confirmed(db, book_id, action="视觉批注")
            require_book_images_confirmed(db, book_id, action="视觉批注")
        except ChapterSplitUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_chapter_confirm",
                "error": str(exc)[:500],
            }
        except ImagesExtractUnconfirmedError as exc:
            return {
                "ok": False,
                "skipped": True,
                "reason": "awaiting_images_confirm",
                "error": str(exc)[:500],
            }
        except LookupError as exc:
            return {"ok": False, "error": str(exc)[:500]}

        out = annotate_image_block(
            db,
            UUID(book_id),
            UUID(block_id),
            tier=use_tier,  # type: ignore[arg-type]
            force=force,
        )
        return {"ok": True, **out}
    except Exception as exc:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:
            pass
        try:
            from sqlalchemy import select

            from backend.core.enums import BlockType
            from backend.models.chapter import DocumentBlock
            from backend.services.chapter_gate import ChapterSplitUnconfirmedError
            from backend.services.vision_annotate import record_vision_fail

            if isinstance(exc, ChapterSplitUnconfirmedError):
                return {
                    "ok": False,
                    "skipped": True,
                    "reason": "awaiting_chapter_confirm",
                    "error": str(exc)[:500],
                }

            block = db.scalar(
                select(DocumentBlock).where(
                    DocumentBlock.id == UUID(block_id),
                    DocumentBlock.book_id == UUID(book_id),
                    DocumentBlock.block_type == BlockType.IMAGE.value,
                )
            )
            if block is not None:
                record_vision_fail(db, block, tier=use_tier, error=str(exc))
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        return {"ok": False, "error": str(exc)[:500]}
    finally:
        db.close()
