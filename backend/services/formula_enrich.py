"""Enrich MinerU text with DeepSeek OCR so inline formulas (e.g. A*) survive."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.adapters.deepseek_ocr.client import (
    DeepSeekOcrError,
    DeepSeekOcrResult,
    get_deepseek_ocr_client,
)
from backend.core import minio_client
from backend.core.config import get_settings
from backend.core.enums import BlockType, TaskStatus, TaskType
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.task import ParseTask
from backend.services.mineru_persist import (
    _items_from_structured_content,
    _persist_content_list,
)

# DeepSeek OCR markers use U+FF5C fullwidth vertical line.
_MARK = "\uff5c"
_SEGMENT_RE = re.compile(
    rf"<{_MARK}ref{_MARK}>(?P<kind>[^<{_MARK}]+)<{_MARK}/ref{_MARK}>"
    rf"<{_MARK}box{_MARK}>\[\[(?P<box>[^\]]+)\]\]<{_MARK}/box{_MARK}>\s*"
    rf"(?P<body>.*?)(?=(?:<{_MARK}ref{_MARK}>|\Z))",
    re.DOTALL,
)


def _parse_box(raw: str) -> list[float] | None:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        return None
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        return None
    # DeepSeek layout boxes are typically 0–1000; normalize to 0–1 for MinerU-style coords.
    if max(vals) > 1.5:
        vals = [v / 1000.0 for v in vals]
    x0, y0, x1, y1 = vals
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def _map_kind(kind: str) -> str:
    value = (kind or "").strip().lower()
    mapping = {
        "title": BlockType.HEADING.value,
        "paragraph_title": BlockType.HEADING.value,
        "heading": BlockType.HEADING.value,
        "text": BlockType.PARAGRAPH.value,
        "equation": BlockType.FORMULA.value,
        "formula": BlockType.FORMULA.value,
        "table": BlockType.TABLE.value,
        "image": BlockType.IMAGE.value,
        "figure": BlockType.IMAGE.value,
        "caption": BlockType.CAPTION.value,
        "footnote": BlockType.FOOTNOTE.value,
        "page_number": BlockType.FOOTNOTE.value,
        "header": BlockType.PARAGRAPH.value,
        "footer": BlockType.FOOTNOTE.value,
    }
    return mapping.get(value, BlockType.PARAGRAPH.value)


_SPAM_MARKERS = (
    "客服",
    "手续费",
    "赔偿差价",
    "期货开户",
    "零佣金",
    "QQ/微信",
    "QQ:",
    "微信:",
    "7help.net",
    "书籍下载请进",
    "加微信",
    "扫码加",
)


def _is_spam_ocr_text(text: str) -> bool:
    value = text or ""
    hits = sum(1 for marker in _SPAM_MARKERS if marker in value)
    if hits >= 2:
        return True
    if "手续费" in value and ("期货" in value or "QQ" in value or "微信" in value):
        return True
    return False


def parse_ocr_page_text(page_text: str, *, page_idx: int) -> list[dict[str, Any]]:
    """Parse one DeepSeek rich-layout OCR page into MinerU-like content items."""
    items: list[dict[str, Any]] = []
    if not page_text or not page_text.strip():
        return items

    for match in _SEGMENT_RE.finditer(page_text):
        kind = match.group("kind").strip()
        body = (match.group("body") or "").strip()
        if not body:
            continue
        # Drop pure page numbers.
        if kind.lower() == "page_number":
            continue
        if _is_spam_ocr_text(body):
            continue
        bbox = _parse_box(match.group("box"))
        block_type = _map_kind(kind)
        item: dict[str, Any] = {
            "type": block_type if block_type != BlockType.HEADING.value else "title",
            "text": body,
            "page_idx": page_idx,
            "source": "deepseek_ocr",
            "ocr_kind": kind,
        }
        if block_type == BlockType.HEADING.value:
            item["text_level"] = 1 if kind.lower() == "title" else 2
        if bbox is not None:
            item["bbox"] = bbox
        items.append(item)
    return items


def ocr_result_to_items(pages: list[dict[str, Any]], *, page_offset: int = 0) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in pages:
        idx = page.get("index")
        if not isinstance(idx, int):
            idx = 0
        text = page.get("text") or ""
        if isinstance(text, str):
            items.extend(parse_ocr_page_text(text, page_idx=idx + page_offset))
    return items


def _page_idx_of(item: dict[str, Any]) -> int:
    page = item.get("page_idx")
    if isinstance(page, int):
        return page
    page = item.get("page_number")
    if isinstance(page, int):
        # 1-based print/page_number → 0-based page_idx
        return page - 1 if page >= 1 else page
    return 0


def _bbox_y0(item: dict[str, Any]) -> float:
    bbox = item.get("bbox")
    if isinstance(bbox, (list, tuple)) and len(bbox) >= 2:
        try:
            return float(bbox[1])
        except (TypeError, ValueError):
            return 0.0
    if isinstance(bbox, dict):
        for key in ("y0", "y", "top"):
            val = bbox.get(key)
            if isinstance(val, (int, float)):
                return float(val)
    return 0.0


def _image_src(item: dict[str, Any]) -> str:
    for key in ("image_source", "image_path", "storage_path"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def snapshot_image_items_from_blocks(db: Session, book_id: UUID) -> list[dict[str, Any]]:
    """Capture MinerU IMAGE blocks before formula enrich wipes DocumentBlock rows."""
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.block_type == BlockType.IMAGE.value,
            )
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    items: list[dict[str, Any]] = []
    for block in blocks:
        meta = dict(block.source_metadata) if isinstance(block.source_metadata, dict) else {}
        src = (
            meta.get("image_source")
            or meta.get("image_path")
            or meta.get("storage_path")
            or ""
        )
        if isinstance(src, str) and src.strip():
            src = src.strip()
        else:
            content = (block.content or "").strip()
            src = content[len("[图片]") :].strip() if content.startswith("[图片]") else ""
        if not src:
            continue
        page_idx = (block.page_number - 1) if isinstance(block.page_number, int) and block.page_number >= 1 else 0
        item: dict[str, Any] = {
            "type": "image",
            "text": block.content or f"[图片] {Path(src.replace(chr(92), '/')).name}",
            "page_idx": page_idx,
            "image_source": meta.get("image_source") or src,
            "image_path": meta.get("image_path") or src,
            "source": "mineru_preserved",
        }
        if meta.get("storage_path"):
            item["storage_path"] = meta["storage_path"]
        if block.bbox is not None:
            item["bbox"] = block.bbox
        items.append(item)
    return items


def image_items_from_structured_payload(payload: Any) -> list[dict[str, Any]]:
    """Pull figure/image nodes out of MinerU structured_content (or content_list)."""
    items = _items_from_structured_content(payload)
    out: list[dict[str, Any]] = []
    for item in items:
        raw = str(item.get("type") or item.get("block_type") or "").lower()
        if raw not in {"image", "figure", BlockType.IMAGE.value.lower()}:
            continue
        if not _image_src(item):
            continue
        cloned = dict(item)
        cloned["type"] = "image"
        cloned["source"] = "mineru_preserved"
        if not (cloned.get("text") or "").strip():
            src = _image_src(cloned)
            cloned["text"] = f"[图片] {src}".strip()
        out.append(cloned)
    return out


def load_mineru_image_items_from_artifacts(
    artifact_keys: dict[str, str] | None,
) -> list[dict[str, Any]]:
    """Recover IMAGE items from stored MinerU structured_content / result.zip."""
    if not artifact_keys:
        return []

    structured_key = artifact_keys.get("structured_content.json")
    if isinstance(structured_key, str) and structured_key:
        try:
            resp = minio_client.get_object(structured_key)
            try:
                payload = json.loads(resp.read())
            finally:
                resp.close()
                resp.release_conn()
            found = image_items_from_structured_payload(payload)
            if found:
                return found
        except Exception:  # noqa: BLE001
            pass

    zip_key = artifact_keys.get("result_zip")
    if not isinstance(zip_key, str) or not zip_key:
        return []
    try:
        resp = minio_client.get_object(zip_key)
        try:
            raw = resp.read()
        finally:
            resp.close()
            resp.release_conn()
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
            for candidate in (
                "structured_content.json",
                "content_list.json",
                "_content_list.json",
            ):
                match = next((n for n in names if n.endswith(candidate) or n == candidate), None)
                if not match:
                    continue
                payload = json.loads(zf.read(match))
                found = image_items_from_structured_payload(payload)
                if found:
                    return found
    except Exception:  # noqa: BLE001
        return []
    return []


def merge_items_preserving_images(
    ocr_items: list[dict[str, Any]],
    image_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep MinerU figures when DeepSeek OCR rewrite has no real image assets."""
    if not image_items:
        return list(ocr_items)

    existing_srcs = {
        Path(_image_src(it).replace("\\", "/")).name
        for it in ocr_items
        if str(it.get("type") or "").lower() in {"image", "figure", BlockType.IMAGE.value.lower()}
        and _image_src(it)
    }
    extras: list[dict[str, Any]] = []
    for item in image_items:
        src = _image_src(item)
        if not src:
            continue
        name = Path(src.replace("\\", "/")).name
        if name and name in existing_srcs:
            continue
        extras.append(item)
        if name:
            existing_srcs.add(name)

    if not extras:
        return list(ocr_items)

    merged = list(ocr_items) + extras
    merged.sort(key=lambda it: (_page_idx_of(it), _bbox_y0(it)))
    return merged


def resolve_parse_artifact_context(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID | None,
) -> tuple[dict[str, str], str | None]:
    task: ParseTask | None = None
    if parse_task_id is not None:
        task = db.get(ParseTask, parse_task_id)
    if task is None:
        task = db.scalar(
            select(ParseTask)
            .where(
                ParseTask.book_id == book_id,
                ParseTask.task_type == TaskType.PARSE.value,
                ParseTask.status.in_(
                    [TaskStatus.PARSED.value, TaskStatus.COMPLETED.value]
                ),
            )
            .order_by(ParseTask.created_at.desc())
            .limit(1)
        )
    params = task.params if task is not None and isinstance(task.params, dict) else {}
    keys = params.get("artifact_keys") or {}
    artifact_keys = keys if isinstance(keys, dict) else {}
    artifact_prefix = None
    if parse_task_id is not None:
        artifact_prefix = f"parses/{book_id}/{parse_task_id}"
    elif task is not None:
        artifact_prefix = f"parses/{book_id}/{task.id}"
    return {str(k): str(v) for k, v in artifact_keys.items() if isinstance(v, str)}, artifact_prefix


def _split_pdf_chunks(pdf_bytes: bytes, chunk_pages: int) -> list[tuple[int, bytes]]:
    """Return (page_offset, chunk_pdf_bytes) slices."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total = len(reader.pages)
    if total <= chunk_pages:
        return [(0, pdf_bytes)]

    chunks: list[tuple[int, bytes]] = []
    for start in range(0, total, chunk_pages):
        writer = PdfWriter()
        end = min(start + chunk_pages, total)
        for i in range(start, end):
            writer.add_page(reader.pages[i])
        buf = io.BytesIO()
        writer.write(buf)
        chunks.append((start, buf.getvalue()))
    return chunks


def enrich_book_with_formula_ocr(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID | None,
    filename: str,
    pdf_bytes: bytes,
    force: bool = False,
) -> dict[str, Any]:
    """Replace chapters/blocks with DeepSeek OCR text when formulas were dropped."""
    settings = get_settings()
    if not settings.formula_enrich_enabled and not force:
        return {"enabled": False, "skipped": True}

    max_bytes = max(1, settings.formula_enrich_max_mb) * 1024 * 1024
    if not force and len(pdf_bytes) > max_bytes:
        return {
            "enabled": True,
            "skipped": True,
            "reason": "pdf_too_large",
            "size_bytes": len(pdf_bytes),
            "max_bytes": max_bytes,
        }

    client = get_deepseek_ocr_client()
    if not client.health():
        return {"enabled": True, "skipped": True, "reason": "no_api_key"}

    use_chunks = force or len(pdf_bytes) > max_bytes
    timeout_sec = (
        settings.formula_enrich_scanned_timeout_sec
        if use_chunks
        else settings.formula_enrich_timeout_sec
    )
    chunk_pages = max(1, settings.formula_enrich_chunk_pages)

    all_pages: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        if use_chunks:
            chunks = _split_pdf_chunks(pdf_bytes, chunk_pages)
        else:
            chunks = [(0, pdf_bytes)]
    except Exception as exc:  # noqa: BLE001
        return {"enabled": True, "ok": False, "error": f"pdf_split_failed: {exc}"[:1000]}

    for offset, chunk in chunks:
        chunk_name = filename
        if use_chunks:
            stem = filename.rsplit(".", 1)[0]
            chunk_name = f"{stem}_p{offset + 1}-{offset + chunk_pages}.pdf"
        try:
            result: DeepSeekOcrResult = client.recognize(
                filename=chunk_name,
                data=chunk,
                timeout_sec=timeout_sec,
            )
            all_pages.extend(result.pages)
            items.extend(ocr_result_to_items(result.pages, page_offset=offset))
        except DeepSeekOcrError as exc:
            errors.append(f"offset={offset}: {exc}")
            continue

    nonempty_pages = sum(1 for p in all_pages if (p.get("text") or "").strip())
    if len(items) < 3:
        return {
            "enabled": True,
            "ok": False,
            "error": "ocr_too_few_items",
            "page_count": len(all_pages),
            "nonempty_pages": nonempty_pages,
            "items": len(items),
            "chunk_errors": errors[:10],
        }

    if parse_task_id is not None:
        key = f"parses/{book_id}/{parse_task_id}/json/deepseek_ocr.json"
        raw = json.dumps(
            {
                "page_count": len(all_pages),
                "pages": all_pages,
                "chunk_errors": errors,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        minio_client.upload_fileobj(key, io.BytesIO(raw), len(raw), "application/json")

    from backend.services.toc_guide import (
        get_toc_draft,
        is_toc_guide_applied,
        reassign_blocks_to_toc_tree,
    )

    book = db.get(Book, book_id)
    preserve_toc = bool(book is not None and is_toc_guide_applied(book))
    artifact_keys, artifact_prefix = resolve_parse_artifact_context(
        db, book_id=book_id, parse_task_id=parse_task_id
    )
    # DeepSeek OCR returns text-only layout; keep MinerU figure assets across rewrite
    # unless DocLayout owns figures (skip MinerU scraps entirely).
    # Use module-level get_settings — a local import here makes get_settings
    # UnboundLocal for the whole function (breaks the call at the top).
    skip_mineru_images = bool(
        settings.doclayout_enabled and settings.doclayout_replace_mineru_images
    )
    preserved_images: list[dict[str, Any]] = []
    if not skip_mineru_images:
        preserved_images = snapshot_image_items_from_blocks(db, book_id)
        if not preserved_images:
            preserved_images = load_mineru_image_items_from_artifacts(artifact_keys)
    ocr_item_count = len(items)
    items = merge_items_preserving_images(items, preserved_images)

    # Keep DocLayout figures inserted in parallel with MinerU/OCR rewrite.
    from sqlalchemy import and_, not_

    db.execute(
        delete(DocumentBlock).where(
            DocumentBlock.book_id == book_id,
            not_(
                and_(
                    DocumentBlock.block_type == BlockType.IMAGE.value,
                    DocumentBlock.source_metadata["extractor"].astext == "doclayout",
                )
            ),
        )
    )
    if not preserve_toc:
        db.execute(delete(Chapter).where(Chapter.book_id == book_id))
    db.flush()

    stats = _persist_content_list(
        db,
        book_id=book_id,
        items=items,
        markdown_text="",
        artifact_keys=artifact_keys or None,
        artifact_prefix=artifact_prefix,
        preserve_toc=preserve_toc,
    )
    if preserve_toc and book is not None:
        hung = reassign_blocks_to_toc_tree(
            db, book_id, offset=get_toc_draft(book).offset
        )
        db.commit()
        stats["toc_hung_blocks"] = hung
        stats["preserve_toc"] = True
    stats.update(
        {
            "enabled": True,
            "ok": True,
            "source": "deepseek_ocr",
            "page_count": len(all_pages),
            "nonempty_pages": nonempty_pages,
            "ocr_items": ocr_item_count,
            "preserved_images": len(preserved_images),
            "chunks": len(chunks),
            "chunk_errors": errors[:10],
            "preserved_doclayout_images": True,
        }
    )
    return stats


def restore_mineru_images_for_book(
    db: Session,
    *,
    book_id: UUID,
    parse_task_id: UUID | None = None,
) -> dict[str, Any]:
    """
    Rebuild blocks from stored DeepSeek OCR + MinerU figures after an enrich wipe.
    Preserves TOC tree when toc_guide was applied.
    """
    from backend.services.toc_guide import (
        get_toc_draft,
        is_toc_guide_applied,
        reassign_blocks_to_toc_tree,
    )

    book = db.get(Book, book_id)
    if book is None:
        return {"ok": False, "error": "book_not_found"}

    artifact_keys, artifact_prefix = resolve_parse_artifact_context(
        db, book_id=book_id, parse_task_id=parse_task_id
    )
    image_items = load_mineru_image_items_from_artifacts(artifact_keys)
    if not image_items:
        return {"ok": False, "error": "no_mineru_images", "artifact_keys": len(artifact_keys)}

    existing_images = db.scalar(
        select(DocumentBlock.id)
        .where(
            DocumentBlock.book_id == book_id,
            DocumentBlock.block_type == BlockType.IMAGE.value,
        )
        .limit(1)
    )
    if existing_images is not None:
        return {
            "ok": True,
            "skipped": True,
            "reason": "images_already_present",
        }

    task_id = parse_task_id
    if task_id is None and artifact_prefix:
        # parses/{book_id}/{task_id}
        parts = artifact_prefix.strip("/").split("/")
        if len(parts) >= 3:
            try:
                task_id = UUID(parts[2])
            except ValueError:
                task_id = None
    if task_id is None:
        return {"ok": False, "error": "no_parse_task_id"}

    ocr_key = f"parses/{book_id}/{task_id}/json/deepseek_ocr.json"
    if not minio_client.object_exists(ocr_key):
        return {"ok": False, "error": "deepseek_ocr_missing", "key": ocr_key}

    resp = minio_client.get_object(ocr_key)
    try:
        payload = json.loads(resp.read())
    finally:
        resp.close()
        resp.release_conn()
    pages = payload.get("pages") if isinstance(payload, dict) else None
    if not isinstance(pages, list) or not pages:
        return {"ok": False, "error": "deepseek_ocr_empty"}

    items = ocr_result_to_items(pages)
    items = merge_items_preserving_images(items, image_items)
    preserve_toc = is_toc_guide_applied(book)

    db.execute(delete(DocumentBlock).where(DocumentBlock.book_id == book_id))
    if not preserve_toc:
        db.execute(delete(Chapter).where(Chapter.book_id == book_id))
    db.flush()

    stats = _persist_content_list(
        db,
        book_id=book_id,
        items=items,
        markdown_text="",
        artifact_keys=artifact_keys or None,
        artifact_prefix=artifact_prefix,
        preserve_toc=preserve_toc,
    )
    hung = 0
    if preserve_toc:
        hung = reassign_blocks_to_toc_tree(
            db, book_id, offset=get_toc_draft(book).offset
        )
        db.commit()
        stats["toc_hung_blocks"] = hung
        stats["preserve_toc"] = True

    return {
        "ok": True,
        "restored_images": len(image_items),
        "image_blocks": stats.get("image_blocks"),
        "blocks": stats.get("blocks"),
        "toc_hung_blocks": hung,
        "preserve_toc": preserve_toc,
    }
