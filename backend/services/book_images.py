"""Resolve and serve book-bound figure images stored in MinIO."""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core import minio_client
from backend.core.enums import BlockType, TaskStatus, TaskType
from backend.models.chapter import DocumentBlock
from backend.models.task import ParseTask
from backend.services.document import DocumentNotFoundError, get_active_book

logger = logging.getLogger(__name__)


def _meta(block: DocumentBlock) -> dict[str, Any]:
    return block.source_metadata if isinstance(block.source_metadata, dict) else {}


def is_image_discarded(block_or_meta: DocumentBlock | dict[str, Any] | None) -> bool:
    """True when the figure was user-deleted (废图) and must not be used anywhere."""
    if block_or_meta is None:
        return False
    if isinstance(block_or_meta, dict):
        meta = block_or_meta
        # API payloads may expose top-level discarded
        if block_or_meta.get("discarded") in (True, "true", "True", "1", 1):
            return True
    else:
        meta = _meta(block_or_meta)
    flag = meta.get("discarded")
    return flag in (True, "true", "True", "1", 1)


def not_discarded_sql_filter():
    """SQLAlchemy filter: exclude discarded IMAGE blocks."""
    from sqlalchemy import or_

    discarded = DocumentBlock.source_metadata["discarded"].astext
    return or_(discarded.is_(None), discarded.notin_(["true", "True", "1"]))


DISCARDED_SQL = (
    "coalesce(source_metadata->>'discarded','') NOT IN ('true','True','1')"
)


def image_basename(block: DocumentBlock) -> str | None:
    meta = _meta(block)
    for key in ("storage_path", "image_source", "image_path"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            name = Path(val.strip().replace("\\", "/")).name
            if name:
                return name
    content = (block.content or "").strip()
    if content.startswith("[图片]"):
        rest = content[len("[图片]") :].strip()
        if rest:
            return Path(rest.replace("\\", "/")).name
    return None


def _latest_parse_artifacts(db: Session, book_id: UUID) -> dict[str, str]:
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
    if task is None:
        return {}
    params = task.params if isinstance(task.params, dict) else {}
    keys = params.get("artifact_keys") or {}
    return keys if isinstance(keys, dict) else {}


def _match_artifact_key(artifacts: dict[str, str], basename: str) -> str | None:
    for key, val in artifacts.items():
        if not isinstance(val, str):
            continue
        if val.endswith("/" + basename) or val.endswith(basename) or Path(val).name == basename:
            return val
        if isinstance(key, str) and (key.endswith(basename) or Path(key).name == basename):
            # artifact map sometimes keys by zip-internal path
            if val.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")) or "/images/" in val:
                return val
    return None


def resolve_image_object_key(db: Session, book_id: UUID, block: DocumentBlock) -> str | None:
    """Return MinIO object key for an image block, if resolvable."""
    meta = _meta(block)
    stored = meta.get("storage_path")
    if isinstance(stored, str) and stored.startswith("parses/"):
        if minio_client.object_exists(stored):
            return stored

    basename = image_basename(block)
    if not basename:
        return None

    artifacts = _latest_parse_artifacts(db, book_id)
    matched = _match_artifact_key(artifacts, basename)
    if matched and minio_client.object_exists(matched):
        return matched

    # Scan exploded images under all parse tasks for this book.
    prefix = f"parses/{book_id}/"
    try:
        client = minio_client.get_minio()
        from backend.core.config import get_settings

        bucket = get_settings().minio_bucket
        for obj in client.list_objects(bucket, prefix=prefix, recursive=True):
            name = obj.object_name or ""
            if "/images/" in name and Path(name).name == basename:
                return name
    except Exception as exc:
        logger.debug("list minio images failed: %s", exc)

    return None


def resolve_image_from_zip(
    db: Session, book_id: UUID, block: DocumentBlock
) -> tuple[bytes, str] | None:
    """Fallback: pull image bytes from result.zip when not exploded to MinIO."""
    basename = image_basename(block)
    if not basename:
        return None
    artifacts = _latest_parse_artifacts(db, book_id)
    zip_key = artifacts.get("result_zip")
    if not zip_key or not minio_client.object_exists(zip_key):
        # try discover
        prefix = f"parses/{book_id}/"
        try:
            from backend.core.config import get_settings

            client = minio_client.get_minio()
            bucket = get_settings().minio_bucket
            for obj in client.list_objects(bucket, prefix=prefix, recursive=True):
                name = obj.object_name or ""
                if name.endswith("/result.zip") or name.endswith("result.zip"):
                    zip_key = name
                    break
        except Exception:
            zip_key = None
    if not zip_key:
        return None
    try:
        obj = minio_client.get_object(zip_key)
        try:
            data = obj.read()
        finally:
            obj.close()
            obj.release_conn()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                if Path(name).name == basename:
                    raw = zf.read(name)
                    ctype = _guess_content_type(basename)
                    return raw, ctype
    except Exception as exc:
        logger.warning("read image from zip failed: %s", exc)
    return None


def _guess_content_type(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lower.endswith(".gif"):
        return "image/gif"
    if lower.endswith(".webp"):
        return "image/webp"
    return "application/octet-stream"


def image_url_for_block(book_id: UUID, block_id: UUID) -> str:
    return f"/api/books/{book_id}/images/{block_id}"


def caption_for_image_block(block: DocumentBlock) -> str | None:
    """Prefer DocLayout/MinerU captions; fall back to non-path content text."""
    meta = _meta(block)
    caps = meta.get("captions")
    parts: list[str] = []
    if isinstance(caps, list):
        for cap in caps:
            if isinstance(cap, dict):
                text = cap.get("content") or cap.get("text") or ""
            elif isinstance(cap, str):
                text = cap
            else:
                continue
            text = str(text).strip()
            if text:
                parts.append(text)
    if parts:
        return "；".join(parts)
    teaching_aux = meta.get("teaching_aux") if isinstance(meta.get("teaching_aux"), dict) else {}
    for key in ("caption_text", "caption", "title", "fig_caption"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for key in ("figure_title", "figure_id"):
        val = teaching_aux.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    content = (block.content or "").strip()
    if content.startswith("[图片]"):
        rest = content[len("[图片]") :].strip()
        if rest and not rest.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
            return rest
    if content and not content.startswith("[图片]"):
        return content
    return None


def serialize_image_block(
    db: Session,
    book_id: UUID,
    block: DocumentBlock,
    *,
    resolve_storage: bool = True,
) -> dict[str, Any]:
    key = resolve_image_object_key(db, book_id, block) if resolve_storage else None
    if not resolve_storage:
        stored = _meta(block).get("storage_path")
        key = stored if isinstance(stored, str) else None
    available = bool(key) or bool(image_basename(block))
    caption = caption_for_image_block(block)
    from backend.services.vision_annotate import vision_fields_for_serialize

    vision_fields = vision_fields_for_serialize(block)
    meta = _meta(block)
    teaching_aux = meta.get("teaching_aux") if isinstance(meta.get("teaching_aux"), dict) else {}
    discarded = is_image_discarded(block)
    return {
        "id": str(block.id),
        "block_id": str(block.id),
        "book_id": str(book_id),
        "chapter_id": str(block.chapter_id) if block.chapter_id else None,
        "page_number": block.page_number,
        "content": block.content,
        "caption": caption,
        "figure_id": teaching_aux.get("figure_id") or meta.get("figure_id"),
        "figure_title": teaching_aux.get("figure_title") or meta.get("caption_text") or caption,
        "extractor": meta.get("extractor"),
        "bbox": block.bbox,
        "order_index": block.order_index,
        "image_url": image_url_for_block(book_id, block.id),
        "storage_path": key or meta.get("storage_path"),
        "available": available and not discarded,
        "discarded": discarded,
        **vision_fields,
    }


def list_book_images(
    db: Session,
    book_id: UUID,
    *,
    limit: int = 100,
    offset: int = 0,
    chapter_id: UUID | None = None,
    chapter_ids: list[UUID] | None = None,
) -> dict[str, Any]:
    get_active_book(db, book_id)
    filters = [
        DocumentBlock.book_id == book_id,
        DocumentBlock.block_type == BlockType.IMAGE.value,
        not_discarded_sql_filter(),
    ]
    from backend.services.document import block_belongs_to_chapter, block_belongs_to_chapters

    if chapter_id is not None:
        filters.append(block_belongs_to_chapter(chapter_id))
    elif chapter_ids:
        filters.append(block_belongs_to_chapters(list(chapter_ids)))
    from sqlalchemy import func

    total = int(
        db.scalar(select(func.count()).select_from(DocumentBlock).where(*filters)) or 0
    )
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(*filters)
            .order_by(
                DocumentBlock.page_number.asc().nullslast(),
                DocumentBlock.order_index.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )
    items = [serialize_image_block(db, book_id, b) for b in blocks]
    return {
        "book_id": str(book_id),
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "chapter_id": str(chapter_id) if chapter_id else None,
    }


def collect_chapter_image_catalog(
    db: Session,
    book_id: UUID,
    *,
    chapter_ids: list[UUID] | None = None,
    max_images: int = 80,
    resolve_storage: bool = False,
) -> list[dict[str, Any]]:
    """Full figure catalog for selected chapters (AI-facing, reading order)."""
    get_active_book(db, book_id)
    filters = [
        DocumentBlock.book_id == book_id,
        DocumentBlock.block_type == BlockType.IMAGE.value,
        not_discarded_sql_filter(),
    ]
    if chapter_ids:
        from backend.services.document import block_belongs_to_chapters

        filters.append(block_belongs_to_chapters(list(chapter_ids)))
    limit = max(0, min(int(max_images), 200))
    if limit <= 0:
        return []
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(*filters)
            .order_by(
                DocumentBlock.page_number.asc().nullslast(),
                DocumentBlock.order_index.asc(),
            )
            .limit(limit)
        ).all()
    )
    return [
        serialize_image_block(db, book_id, b, resolve_storage=resolve_storage)
        for b in blocks
        if not is_image_discarded(b)
    ]


def _image_is_understood(img: dict[str, Any]) -> bool:
    """True when VLM produced clear, usable semantics for tutorial grounding.

    Requires non-skipped annotation with a teaching point, or summary+object.
    Low-confidence / vague captions alone do not qualify.
    """
    if img.get("vision_skipped"):
        return False
    vision = img.get("vision") if isinstance(img.get("vision"), dict) else None
    if vision and vision.get("skipped"):
        return False

    summary = str(
        img.get("vision_summary") or (vision or {}).get("summary") or ""
    ).strip()
    teaching = str(
        img.get("teaching_point") or (vision or {}).get("teaching_point") or ""
    ).strip()
    obj_id = str(
        img.get("object_identity") or (vision or {}).get("object_identity") or ""
    ).strip()

    conf_raw = img.get("vision_confidence")
    if conf_raw is None and vision is not None:
        conf_raw = vision.get("confidence")
    try:
        confidence = float(conf_raw) if conf_raw is not None else None
    except (TypeError, ValueError):
        confidence = None
    if confidence is not None and confidence < 0.35:
        return False

    # Need pedagogical meaning — caption-only / bare object is not enough.
    if teaching and len(teaching) >= 8:
        return True
    if summary and len(summary) >= 12 and obj_id and len(obj_id) >= 2:
        return True
    return False


def figures_for_tutorial(
    db: Session,
    book_id: UUID,
    *,
    chapter_ids: list[UUID] | None = None,
    max_images: int = 80,
    require_understood: bool = True,
    resolve_storage: bool = False,
) -> list[dict[str, Any]]:
    """Chapter figures for tutorial generation.

    When ``require_understood`` (default), only VLM-understood figures with
    clear semantics are returned. Unparsed / unclear images are excluded —
    never fall back to caption-only fillers for tutorial prompts.
    """
    # Over-fetch then filter so understood figures are not truncated early.
    fetch_n = max(int(max_images), min(200, int(max_images) * 3))
    raw = collect_chapter_image_catalog(
        db,
        book_id,
        chapter_ids=chapter_ids,
        max_images=fetch_n,
        resolve_storage=resolve_storage,
    )
    usable = [
        img
        for img in raw
        if img.get("block_id")
        and img.get("image_url")
        and not img.get("vision_skipped")
        and not img.get("discarded")
        and not is_image_discarded(img)
    ]
    understood = [img for img in usable if _image_is_understood(img)]
    if require_understood:
        chosen = understood
    else:
        chosen = understood + [img for img in usable if img not in understood]
    return chosen[: max(0, min(int(max_images), 200))]


def discard_book_image(
    db: Session,
    book_id: UUID,
    block_id: UUID,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Mark an IMAGE block as discarded (废图).

    After discard the figure is excluded from list/search/tutorial/embedding/vision
    and image bytes return 404. Embedding rows for this block are removed.
    """
    from datetime import datetime, timezone

    from sqlalchemy import delete

    from backend.models.embedding import EmbeddingChunk
    from backend.services.embedding_index import SOURCE_BLOCK

    get_active_book(db, book_id)
    block = db.scalar(
        select(DocumentBlock).where(
            DocumentBlock.id == block_id,
            DocumentBlock.book_id == book_id,
            DocumentBlock.block_type == BlockType.IMAGE.value,
        )
    )
    if block is None:
        raise DocumentNotFoundError(f"image block {block_id} not found")

    meta = dict(_meta(block))
    already = is_image_discarded(meta)
    meta["discarded"] = True
    meta["discarded_at"] = datetime.now(timezone.utc).isoformat()
    if reason:
        meta["discard_reason"] = str(reason)[:200]
    block.source_metadata = meta
    db.add(block)

    emb_deleted = db.execute(
        delete(EmbeddingChunk).where(
            EmbeddingChunk.source_type == SOURCE_BLOCK,
            EmbeddingChunk.source_id == block_id,
        )
    ).rowcount or 0

    db.commit()
    return {
        "ok": True,
        "book_id": str(book_id),
        "block_id": str(block_id),
        "discarded": True,
        "already_discarded": already,
        "embeddings_deleted": int(emb_deleted),
    }


def open_book_image(
    db: Session, book_id: UUID, block_id: UUID
) -> tuple[Any, str, str]:
    """Return (stream_or_bytes, content_type, filename). Caller closes stream if needed."""
    get_active_book(db, book_id)
    block = db.scalar(
        select(DocumentBlock).where(
            DocumentBlock.id == block_id,
            DocumentBlock.book_id == book_id,
            DocumentBlock.block_type == BlockType.IMAGE.value,
        )
    )
    if block is None:
        raise DocumentNotFoundError(f"image block {block_id} not found")
    if is_image_discarded(block):
        raise DocumentNotFoundError(f"image block {block_id} discarded")

    key = resolve_image_object_key(db, book_id, block)
    basename = image_basename(block) or f"{block_id}.bin"
    if key:
        # Persist binding for next time
        meta = dict(_meta(block))
        if meta.get("storage_path") != key:
            meta["storage_path"] = key
            block.source_metadata = meta
            try:
                db.commit()
            except Exception:
                db.rollback()
        obj = minio_client.get_object(key)
        return obj, _guess_content_type(basename), basename

    zipped = resolve_image_from_zip(db, book_id, block)
    if zipped:
        raw, ctype = zipped
        return io.BytesIO(raw), ctype, basename

    raise DocumentNotFoundError(f"image file for block {block_id} not found in storage")


def bind_storage_paths_on_persist(
    *,
    artifact_keys: dict[str, str] | None,
    artifact_prefix: str | None,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Attach absolute MinIO storage_path onto image block metadata at persist time."""
    out = dict(meta)
    rel = out.get("image_source") or out.get("image_path")
    if not isinstance(rel, str) or not rel.strip():
        return out
    basename = Path(rel.replace("\\", "/")).name
    if not basename:
        return out

    if artifact_keys:
        matched = _match_artifact_key(artifact_keys, basename)
        if matched:
            out["storage_path"] = matched
            return out

    if artifact_prefix:
        out["storage_path"] = f"{artifact_prefix.rstrip('/')}/images/{basename}"
    return out


__all__ = [
    "bind_storage_paths_on_persist",
    "caption_for_image_block",
    "collect_chapter_image_catalog",
    "discard_book_image",
    "is_image_discarded",
    "not_discarded_sql_filter",
    "DISCARDED_SQL",
    "image_basename",
    "image_url_for_block",
    "list_book_images",
    "open_book_image",
    "resolve_image_object_key",
    "serialize_image_block",
    "figures_for_tutorial",
    "_image_is_understood",
]
