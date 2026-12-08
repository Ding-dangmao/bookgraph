"""Persist DocLayout figures into document_blocks; replace MinerU IMAGE scraps.

Supports chunked extract + commit every N figures so long books surface
progressively while MinerU text parse runs in parallel.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.core import minio_client
from backend.core.config import get_settings
from backend.core.enums import BlockType
from backend.models.chapter import DocumentBlock
from backend.services.doclayout_client import DocLayoutError, extract_figures_from_pdf

logger = logging.getLogger(__name__)


def _chapter_for_page(
    db: Session, book_id: UUID, page: int | None
) -> tuple[UUID | None, list[str]]:
    """Hang image by PDF display page — same rules as text blocks."""
    if page is None:
        return None, []
    from backend.services.toc_guide import chapter_page_covers, resolve_chapters_for_page

    root_id, covers = chapter_page_covers(db, book_id)
    if root_id is None:
        return None, []
    primary, all_ids = resolve_chapters_for_page(page, root_id=root_id, covers=covers)
    return primary, [str(x) for x in all_ids]


def _delete_mineru_image_objects(book_id: UUID, parse_task_id: UUID) -> int:
    """Remove exploded MinerU images under this parse prefix (keep result.zip)."""
    prefix = f"parses/{book_id}/{parse_task_id}/images/"
    removed = 0
    try:
        client = minio_client.get_minio()
        bucket = get_settings().minio_bucket
        for obj in client.list_objects(bucket, prefix=prefix, recursive=True):
            name = obj.object_name or ""
            if "/doclayout_" in name or name.endswith("/doclayout"):
                continue
            if name.startswith(prefix):
                client.remove_object(bucket, name)
                removed += 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("cleanup mineru images failed: %s", exc)
    return removed


def clear_book_image_blocks(db: Session, book_id: UUID) -> int:
    """Delete all IMAGE rows for a book (DocLayout re-extract start)."""
    from sqlalchemy import func

    n = int(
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
    db.execute(
        delete(DocumentBlock).where(
            DocumentBlock.book_id == book_id,
            DocumentBlock.block_type == BlockType.IMAGE.value,
        )
    )
    db.commit()
    return n


def _next_order_base(db: Session, book_id: UUID) -> int:
    max_order = db.scalar(
        select(DocumentBlock.order_index)
        .where(DocumentBlock.book_id == book_id)
        .order_by(DocumentBlock.order_index.desc())
        .limit(1)
    )
    return int(max_order or 0) + 1


def insert_doclayout_figure_items(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID,
    items: list[Any],
    order_base: int | None = None,
    commit_every: int = 10,
) -> dict[str, Any]:
    """Upload + insert DocLayout items; commit every ``commit_every`` figures."""
    commit_every = max(1, int(commit_every or 10))
    artifact_prefix = f"parses/{book_id}/{parse_task_id}"
    base = order_base if order_base is not None else _next_order_base(db, book_id)
    inserted = 0
    pending = 0

    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        b64 = item.get("image_b64") or ""
        if not b64:
            continue
        try:
            raw = base64.b64decode(b64)
        except Exception:
            continue
        page = int(item.get("page") or 0) or None
        fig_key = str(item.get("id") or f"p{page or 0}_f{i + 1}")
        sha = hashlib.sha256(raw).hexdigest()[:16]
        object_name = f"{artifact_prefix}/images/doclayout_{fig_key}_{sha}.png"
        minio_client.put_bytes(object_name, raw, content_type="image/png")

        caption = (
            item.get("caption_text")
            or item.get("figure_title")
            or item.get("figure_id")
            or ""
        )
        content = f"[图片] {caption}".strip() if caption else f"[图片] {fig_key}"
        meta: dict[str, Any] = {
            "extractor": "doclayout",
            "extractor_version": "DocLayout-YOLO-universal",
            "figure_key": fig_key,
            "image_source": f"images/doclayout_{fig_key}.png",
            "storage_path": object_name,
            "caption_text": item.get("caption_text") or "",
            "caption_boxes": item.get("caption_boxes") or [],
            "caption_text_source": item.get("caption_text_source") or "",
            "teaching_aux": {
                "figure_id": item.get("figure_id") or "",
                "figure_title": item.get("figure_title") or "",
            },
            "provenance": {
                "dpi": item.get("dpi"),
                "bbox_norm": item.get("bbox_norm"),
                "bbox_xyxy": item.get("bbox_xyxy"),
                "detector_confidence": item.get("confidence"),
                "class": item.get("class"),
                "extracted_at": item.get("extracted_at"),
            },
            "content_hash": f"sha256:{hashlib.sha256(raw).hexdigest()}",
        }
        if caption:
            meta["captions"] = [caption]
            meta["caption"] = caption

        chapter_id, chapter_ids = _chapter_for_page(db, book_id, page)
        block = DocumentBlock(
            book_id=book_id,
            chapter_id=chapter_id,
            chapter_ids=chapter_ids,
            block_type=BlockType.IMAGE.value,
            content=content,
            page_number=page,
            order_index=base + inserted,
            bbox=item.get("bbox_norm"),
            coord_system="doclayout_norm",
            source_metadata=meta,
        )
        db.add(block)
        inserted += 1
        pending += 1
        if pending >= commit_every:
            db.commit()
            pending = 0

    if pending:
        db.commit()

    return {
        "ok": True,
        "inserted": inserted,
        "order_base": base,
        "commit_every": commit_every,
    }


def extract_and_persist_doclayout_chunked(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID,
    pdf_bytes: bytes,
    filename: str = "book.pdf",
    book_title: str = "",
    chunk_pages: int | None = None,
    commit_every: int | None = None,
    clear_existing: bool = True,
) -> dict[str, Any]:
    """Page-chunk DocLayout extract; persist every ``commit_every`` figures."""
    settings = get_settings()
    if not settings.doclayout_enabled:
        return {"ok": False, "skipped": True, "reason": "disabled"}

    from pypdf import PdfReader
    import io

    total_pages = len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    chunk = max(1, int(chunk_pages or getattr(settings, "doclayout_chunk_pages", 40) or 40))
    every = max(1, int(commit_every or getattr(settings, "doclayout_persist_batch", 10) or 10))

    replaced = 0
    if clear_existing:
        replaced = clear_book_image_blocks(db, book_id)

    inserted = 0
    chunks = 0
    errors: list[str] = []
    order_base = _next_order_base(db, book_id)

    start = 1
    while start <= total_pages:
        end = min(total_pages, start + chunk - 1)
        chunks += 1
        try:
            payload = extract_figures_from_pdf(
                pdf_bytes,
                filename=filename,
                book_id=str(book_id),
                book_title=book_title,
                start_page=start,
                end_page=end,
            )
            items = payload.get("items") or []
            if not isinstance(items, list):
                raise DocLayoutError("invalid doclayout items")
            # Normalize page numbers: service may return absolute or chunk-local.
            # Prefer absolute page field from service; keep as-is.
            out = insert_doclayout_figure_items(
                db,
                book_id=book_id,
                parse_task_id=parse_task_id,
                items=items,
                order_base=order_base + inserted,
                commit_every=every,
            )
            inserted += int(out.get("inserted") or 0)
            logger.info(
                "doclayout chunk book=%s pages=%s-%s inserted=%s total=%s",
                book_id,
                start,
                end,
                out.get("inserted"),
                inserted,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "doclayout chunk failed book=%s pages=%s-%s: %s",
                book_id,
                start,
                end,
                exc,
            )
            errors.append(f"{start}-{end}: {exc}"[:300])
        start = end + 1

    removed_objs = _delete_mineru_image_objects(book_id, parse_task_id)
    # Figures were appended past every body block; restore page reading order so
    # section windows and evidence spans stay inside their chapter.
    from backend.services.document import renumber_block_order

    reorder = renumber_block_order(db, book_id)
    db.commit()
    return {
        "ok": True,
        "inserted": inserted,
        "replaced_old_blocks": replaced,
        "removed_minio_objects": removed_objs,
        "pages": total_pages,
        "chunks": chunks,
        "block_reorder": reorder,
        "commit_every": every,
        "chunk_pages": chunk,
        "chunk_errors": errors[:20],
    }


def replace_book_images_with_doclayout(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID,
    pdf_bytes: bytes,
    filename: str = "book.pdf",
    book_title: str = "",
    start_page: int = 1,
    end_page: int = 0,
    prefetched: dict[str, Any] | None = None,
    commit_every: int | None = None,
) -> dict[str, Any]:
    """
    Call DocLayout (or use prefetched items), clear IMAGE blocks, insert in
    batches of ``commit_every`` (default 10).
    """
    settings = get_settings()
    if not settings.doclayout_enabled:
        return {"ok": False, "skipped": True, "reason": "disabled"}

    every = max(1, int(commit_every or getattr(settings, "doclayout_persist_batch", 10) or 10))

    if isinstance(prefetched, dict) and prefetched.get("ok"):
        items = prefetched.get("items") or []
        if not isinstance(items, list):
            raise DocLayoutError("invalid doclayout items")
        replaced = clear_book_image_blocks(db, book_id)
        out = insert_doclayout_figure_items(
            db,
            book_id=book_id,
            parse_task_id=parse_task_id,
            items=items,
            commit_every=every,
        )
        removed_objs = _delete_mineru_image_objects(book_id, parse_task_id)
        from backend.services.document import renumber_block_order

        reorder = renumber_block_order(db, book_id)
        db.commit()
        return {
            "ok": True,
            "inserted": out.get("inserted"),
            "replaced_old_blocks": replaced,
            "removed_minio_objects": removed_objs,
            "pages": prefetched.get("pages"),
            "doclayout_count": prefetched.get("count"),
            "commit_every": every,
            "block_reorder": reorder,
        }

    # Optional single-range extract when caller pins start/end; else full chunked.
    if start_page > 1 or end_page > 0:
        payload = extract_figures_from_pdf(
            pdf_bytes,
            filename=filename,
            book_id=str(book_id),
            book_title=book_title,
            start_page=start_page,
            end_page=end_page,
        )
        items = payload.get("items") or []
        if not isinstance(items, list):
            raise DocLayoutError("invalid doclayout items")
        replaced = clear_book_image_blocks(db, book_id)
        out = insert_doclayout_figure_items(
            db,
            book_id=book_id,
            parse_task_id=parse_task_id,
            items=items,
            commit_every=every,
        )
        removed_objs = _delete_mineru_image_objects(book_id, parse_task_id)
        from backend.services.document import renumber_block_order

        reorder = renumber_block_order(db, book_id)
        db.commit()
        return {
            "ok": True,
            "inserted": out.get("inserted"),
            "replaced_old_blocks": replaced,
            "removed_minio_objects": removed_objs,
            "pages": payload.get("pages"),
            "doclayout_count": payload.get("count"),
            "commit_every": every,
            "block_reorder": reorder,
        }

    return extract_and_persist_doclayout_chunked(
        db,
        book_id=book_id,
        parse_task_id=parse_task_id,
        pdf_bytes=pdf_bytes,
        filename=filename,
        book_title=book_title,
        commit_every=every,
        clear_existing=True,
    )


__all__ = [
    "clear_book_image_blocks",
    "insert_doclayout_figure_items",
    "extract_and_persist_doclayout_chunked",
    "replace_book_images_with_doclayout",
]
