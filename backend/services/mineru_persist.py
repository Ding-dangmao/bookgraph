"""Persist MinerU ZIP outputs into chapters / document_blocks."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.core.enums import BlockType
from backend.core import minio_client
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.services.code_preserve import (
    compute_code_quality,
    expand_content_items,
    is_code_preserve,
    items_from_markdown_with_code,
)
from backend.services.text_normalize import has_pua, normalize_block_text

# EPUB/MinerU often emits TOC/body titles as markdown links, not heading blocks.
_EPUB_MD_LINK_RE = re.compile(r"^\[([^\]]+)\]\(#[^)]+\)$")
_MD_BOLD_RE = re.compile(r"^\*\*(.+?)\*\*$")
_MD_ATX_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_STRUCT_TITLE_RE = re.compile(
    r"(上篇|下篇|中篇|"
    r"第[一二三四五六七八九十百零〇两\d]+\s*[篇章节部]|"
    r"chapter\s*\d+|section\s*\d+)",
    re.IGNORECASE,
)
_FRONT_MATTER_RE = re.compile(
    r"^(自序|序言|序|前言|引言|结语|后记|附录|参考文献)\b"
)


CONTENT_LIST_NAMES = (
    "content_list.json",
    "_content_list.json",
)
MIDDLE_JSON_SUFFIXES = (
    "middle.json",
    "_middle.json",
)
STRUCTURED_CONTENT_NAMES = (
    "structured_content.json",
    "_structured_content.json",
)


def _find_member(names: list[str], *candidates: str) -> str | None:
    lowered = {n.lower(): n for n in names}
    for cand in candidates:
        for key, original in lowered.items():
            if key.endswith(cand.lower()) or key == cand.lower():
                return original
    # fuzzy contains
    for cand in candidates:
        token = cand.lower().replace(".json", "")
        for key, original in lowered.items():
            if token in key and key.endswith(".json"):
                return original
    return None


def _map_block_type(raw: str | None) -> str:
    value = (raw or "").lower()
    mapping = {
        "title": BlockType.HEADING.value,
        "heading": BlockType.HEADING.value,
        "text": BlockType.PARAGRAPH.value,
        "plain_text": BlockType.PARAGRAPH.value,
        "paragraph": BlockType.PARAGRAPH.value,
        "list": BlockType.LIST.value,
        "index": BlockType.LIST.value,
        "table": BlockType.TABLE.value,
        "image": BlockType.IMAGE.value,
        "figure": BlockType.IMAGE.value,
        "caption": BlockType.CAPTION.value,
        "equation": BlockType.FORMULA.value,
        "formula": BlockType.FORMULA.value,
        "code": BlockType.CODE.value,
        "code_block": BlockType.CODE.value,
        "listing": BlockType.CODE.value,
        "source_code": BlockType.CODE.value,
        "source": BlockType.CODE.value,
        "footnote": BlockType.FOOTNOTE.value,
        "header": BlockType.PARAGRAPH.value,
        "footer": BlockType.FOOTNOTE.value,
    }
    return mapping.get(value, BlockType.PARAGRAPH.value)


def _flatten_content_spans(value: Any) -> str:
    """Join MinerU middle_json content spans (text / equation latex)."""
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for span in value:
        if isinstance(span, str):
            if span.strip():
                parts.append(span)
            continue
        if not isinstance(span, dict):
            continue
        piece = (
            span.get("latex")
            or span.get("text")
            or span.get("content")
            or span.get("html")
            or ""
        )
        if isinstance(piece, list):
            piece = _flatten_content_spans(piece)
        if isinstance(piece, str) and piece.strip():
            span_type = str(span.get("type") or "").lower()
            if span_type in {"equation", "formula"} and not piece.startswith("$"):
                parts.append(f"${piece}$")
            else:
                parts.append(piece)
    return "".join(parts)


def _extract_text(item: dict[str, Any]) -> str:
    """Extracted item text, normalized for PUA glyph digits and compat chars."""
    return normalize_block_text(_extract_text_raw(item))


def _extract_text_raw(item: dict[str, Any]) -> str:
    for key in ("text", "content", "latex", "html", "md"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list):
            flat = _flatten_content_spans(val)
            if flat.strip():
                return flat
    table = item.get("table_body")
    if isinstance(table, str) and table.strip():
        return table
    raw_type = str(item.get("type") or item.get("block_type") or "").lower()
    if raw_type in {"equation", "formula"}:
        image = item.get("image_source") or item.get("image_path") or ""
        return f"[公式] {image}".strip() if image else "[公式]"
    return json.dumps(item, ensure_ascii=False)


def _heading_level(item: dict[str, Any]) -> int:
    for key in ("text_level", "level", "heading_level"):
        val = item.get(key)
        if isinstance(val, int) and 1 <= val <= 6:
            return val
        if isinstance(val, str) and val.isdigit():
            level = int(val)
            if 1 <= level <= 6:
                return level
    return 1


def _strip_display_title(text: str) -> str:
    t = (text or "").strip()
    m = _EPUB_MD_LINK_RE.match(t)
    if m:
        return m.group(1).strip()
    m = _MD_BOLD_RE.match(t)
    if m:
        return m.group(1).strip()
    return t


def _norm_title_key(title: str) -> str:
    t = _strip_display_title(title)
    t = t.replace("\u3000", "").replace(" ", "")
    return t.lower()


def infer_heading_level_from_title(title: str) -> int:
    t = (title or "").strip()
    if re.search(r"(上篇|下篇|中篇|第[一二三四五六七八九十百零〇两\d]+\s*篇)", t):
        return 1
    if re.search(r"第[一二三四五六七八九十百零〇两\d]+\s*章|chapter\s*\d+", t, re.I):
        return 2
    if re.search(r"第[一二三四五六七八九十百零〇两\d]+\s*节|section\s*\d+", t, re.I):
        return 3
    if _FRONT_MATTER_RE.match(t):
        return 1
    return 2


def _looks_like_structural_title(title: str) -> bool:
    t = (title or "").strip()
    if len(t) < 2 or len(t) > 80:
        return False
    if _STRUCT_TITLE_RE.search(t):
        return True
    if _FRONT_MATTER_RE.match(t):
        return True
    return False


def _extract_toc_title_levels(texts: list[str]) -> tuple[dict[str, int], int]:
    """Parse EPUB-style TOC into {norm_title: level} and inclusive toc_end index."""
    toc_start: int | None = None
    for i, raw in enumerate(texts):
        label = re.sub(r"\s+", "", (raw or "").strip()).lower()
        if label in {"目录", "contents", "tableofcontents"}:
            toc_start = i
            break

    if toc_start is None:
        for i, raw in enumerate(texts):
            if not _EPUB_MD_LINK_RE.match((raw or "").strip()):
                continue
            hits = sum(
                1
                for j in range(i, min(i + 20, len(texts)))
                if _EPUB_MD_LINK_RE.match((texts[j] or "").strip())
            )
            if hits >= 5:
                toc_start = i
                break

    if toc_start is None:
        return {}, -1

    levels: dict[str, int] = {}
    toc_end = toc_start
    link_count = 0
    for j in range(toc_start + 1, len(texts)):
        raw = (texts[j] or "").strip()
        m = _EPUB_MD_LINK_RE.match(raw)
        if m:
            title = m.group(1).strip()
            key = _norm_title_key(title)
            if key and key not in levels:
                levels[key] = infer_heading_level_from_title(title)
            link_count += 1
            toc_end = j
            continue
        plain = _strip_display_title(raw)
        if plain in {"封面", "扉页", "版权", "版权信息"} or plain.startswith("版权"):
            toc_end = j
            continue
        if link_count >= 3:
            break
        toc_end = j

    if link_count < 3:
        return {}, -1
    return levels, toc_end


def promote_markdown_atx_headings(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Promote paragraph rows that are pure Markdown ATX headings (``# Title``)."""
    if not items:
        return items
    out: list[dict[str, Any]] = []
    for item in items:
        new_item = dict(item)
        raw_type = str(new_item.get("type") or new_item.get("block_type") or "").lower()
        if raw_type in {"heading", "title"}:
            out.append(new_item)
            continue
        text = (_extract_text(new_item) or "").strip()
        # Single-line ATX only — avoid promoting multi-paragraph markdown blobs
        if "\n" in text:
            out.append(new_item)
            continue
        m = _MD_ATX_RE.match(text)
        if not m:
            out.append(new_item)
            continue
        title = m.group(2).strip()
        # Drop trailing markdown hashes / links noise
        title = re.sub(r"\s+#+\s*$", "", title).strip()
        title = _EPUB_MD_LINK_RE.sub(r"\1", title).strip()
        if len(title) < 2 or len(title) > 200:
            out.append(new_item)
            continue
        level = min(6, max(1, len(m.group(1))))
        new_item["type"] = "heading"
        new_item["text"] = title
        new_item["text_level"] = level
        new_item["heading_promoted"] = "markdown_atx"
        out.append(new_item)
    return out


def promote_epub_style_headings(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    When MinerU leaves EPUB titles as paragraphs/markdown links, promote body
    titles that match the in-book TOC into heading blocks so chapter trees form.
    Always also promotes Markdown ATX headings embedded as paragraphs.
    """
    if not items:
        return items

    # Hub/PDF summaries often store real section titles as ``# …`` paragraphs.
    items = promote_markdown_atx_headings(items)

    texts = [_extract_text(it) for it in items]
    existing_headings = 0
    for it in items:
        raw = str(it.get("type") or it.get("block_type") or "").lower()
        if raw in {"heading", "title"}:
            existing_headings += 1
    epub_links = sum(1 for t in texts if _EPUB_MD_LINK_RE.match((t or "").strip()))
    toc_levels, toc_end = _extract_toc_title_levels(texts)

    # Already has a real outline — leave MinerU headings alone (ATX already applied).
    if existing_headings >= 5 and (not toc_levels or existing_headings >= max(5, len(toc_levels) // 2)):
        return items
    if not toc_levels and epub_links < 5 and existing_headings > 0:
        return items

    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        new_item = dict(item)
        raw_type = str(new_item.get("type") or new_item.get("block_type") or "").lower()
        if raw_type in {"heading", "title"}:
            out.append(new_item)
            continue

        text = (texts[i] or "").strip()
        if toc_end >= 0 and i <= toc_end:
            out.append(new_item)
            continue

        display = _strip_display_title(text)
        key = _norm_title_key(display)
        promote = False
        level = 2

        if toc_levels and key in toc_levels and key not in seen:
            promote = True
            level = toc_levels[key]
            seen.add(key)
        elif (
            not toc_levels
            and key not in seen
            and _looks_like_structural_title(display)
            and (_EPUB_MD_LINK_RE.match(text) or _MD_BOLD_RE.match(text))
        ):
            promote = True
            level = infer_heading_level_from_title(display)
            seen.add(key)

        if promote:
            new_item["type"] = "heading"
            new_item["text"] = display
            new_item["text_level"] = level
            new_item["heading_promoted"] = "epub_toc"

        out.append(new_item)
    return out


def strip_images_from_zip(zip_bytes: bytes) -> bytes:
    """Drop raster members from MinerU ZIP (keep md/json). Saves MinIO when DocLayout owns figures."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as src, zipfile.ZipFile(
        out, "w", compression=zipfile.ZIP_DEFLATED
    ) as dst:
        for info in src.infolist():
            if info.is_dir():
                continue
            lower = info.filename.lower()
            if lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")):
                continue
            dst.writestr(info, src.read(info))
    return out.getvalue()


def store_parse_artifacts(
    *,
    book_id: UUID,
    parse_task_id: UUID,
    zip_bytes: bytes,
    skip_images: bool = False,
) -> dict[str, str]:
    """Upload ZIP and exploded useful files to MinIO. Returns object key map."""
    prefix = f"parses/{book_id}/{parse_task_id}"
    keys: dict[str, str] = {}

    store_bytes = strip_images_from_zip(zip_bytes) if skip_images else zip_bytes

    zip_key = f"{prefix}/result.zip"
    minio_client.upload_fileobj(
        zip_key,
        io.BytesIO(store_bytes),
        len(store_bytes),
        "application/zip",
    )
    keys["result_zip"] = zip_key
    if skip_images:
        keys["mineru_images_skipped"] = "1"

    # Huge MinerU ZIPs (500MB+) can contain tens of thousands of equation images.
    # Always keep the ZIP; only explode text/json artifacts for debugging.
    # When DocLayout owns figures, never explode MinerU rasters.
    explode_images = (not skip_images) and len(store_bytes) < 80 * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(store_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            lower = name.lower()
            if lower.endswith(".md"):
                object_key = f"{prefix}/markdown/{Path(name).name}"
                ctype = "text/markdown"
            elif lower.endswith(".json"):
                object_key = f"{prefix}/json/{Path(name).name}"
                ctype = "application/json"
            elif lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                if not explode_images:
                    continue
                object_key = f"{prefix}/images/{Path(name).name}"
                ctype = "application/octet-stream"
            else:
                continue
            raw = zf.read(info)
            minio_client.upload_fileobj(object_key, io.BytesIO(raw), len(raw), ctype)
            keys[name] = object_key
    return keys


def _preserves_toc_chapters(db: Session, book_id: UUID) -> bool:
    book = db.get(Book, book_id)
    if book is None:
        return False
    from backend.services.toc_guide import is_toc_guide_applied

    return is_toc_guide_applied(book)


def persist_structured_content(
    db: Session,
    *,
    book_id: UUID,
    zip_bytes: bytes,
    parse_options: dict[str, Any] | None = None,
    artifact_keys: dict[str, str] | None = None,
    parse_task_id: UUID | None = None,
    skip_mineru_images: bool = False,
) -> dict[str, int]:
    """Replace chapters/blocks for a book from MinerU ZIP contents.

    If TOC-guide chapters were already applied, keep the chapter tree and only
    refresh blocks, hanging them onto chapters by page range.

    ``skip_mineru_images``: do not insert MinerU IMAGE blocks (DocLayout will own figures).
    """
    preserve_toc = _preserves_toc_chapters(db, book_id)
    db.execute(delete(DocumentBlock).where(DocumentBlock.book_id == book_id))
    if not preserve_toc:
        db.execute(delete(Chapter).where(Chapter.book_id == book_id))
    db.flush()

    promote = is_code_preserve(parse_options)
    artifact_prefix = (
        f"parses/{book_id}/{parse_task_id}" if parse_task_id is not None else None
    )

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = zf.namelist()
        content_list_name = _find_member(names, *CONTENT_LIST_NAMES, "content_list")
        markdown_name = next((n for n in names if n.lower().endswith(".md")), None)
        middle_name = _find_member(names, *MIDDLE_JSON_SUFFIXES, "middle")

        items: list[dict[str, Any]] = []
        if content_list_name:
            payload = json.loads(zf.read(content_list_name))
            if isinstance(payload, list):
                items = [x for x in payload if isinstance(x, dict)]
            elif isinstance(payload, dict):
                maybe = payload.get("pdf_info") or payload.get("content_list") or []
                if isinstance(maybe, list):
                    # middle-like
                    for page in maybe:
                        if isinstance(page, dict):
                            for block in page.get("preproc_blocks") or page.get("para_blocks") or []:
                                if isinstance(block, dict):
                                    items.append(block)

        markdown_text = ""
        if markdown_name:
            markdown_text = zf.read(markdown_name).decode("utf-8", errors="replace")

        if not items and middle_name:
            payload = json.loads(zf.read(middle_name))
            if isinstance(payload, dict):
                for page in payload.get("pdf_info") or []:
                    if not isinstance(page, dict):
                        continue
                    for block in page.get("preproc_blocks") or page.get("para_blocks") or []:
                        if isinstance(block, dict):
                            items.append(block)

        structured_name = _find_member(
            names, *STRUCTURED_CONTENT_NAMES, "structured_content"
        )
        if not items and structured_name:
            items = _items_from_structured_content(json.loads(zf.read(structured_name)))

        if not items and markdown_text:
            items = (
                items_from_markdown_with_code(markdown_text)
                if promote
                else _items_from_markdown_headings(markdown_text)
            )

        if items and promote:
            items = expand_content_items(
                items,
                promote_fenced=True,
                promote_code_like=True,
            )

        if not items:
            stats = _persist_markdown_fallback(
                db,
                book_id=book_id,
                markdown_text=markdown_text,
                preserve_toc=preserve_toc,
            )
        else:
            stats = _persist_content_list(
                db,
                book_id=book_id,
                items=items,
                markdown_text=markdown_text,
                artifact_keys=artifact_keys,
                artifact_prefix=artifact_prefix,
                preserve_toc=preserve_toc,
                skip_mineru_images=skip_mineru_images,
            )

        if preserve_toc:
            from backend.services.toc_guide import get_toc_draft, reassign_blocks_to_toc_tree

            book = db.get(Book, book_id)
            offset = get_toc_draft(book).offset if book is not None else None
            hung = reassign_blocks_to_toc_tree(db, book_id, offset=offset)
            db.commit()
            stats = {**stats, "toc_hung_blocks": hung, "preserve_toc": True}

        stats = {**stats, **compute_code_quality(stats)}
        if parse_options:
            stats["parse_mode"] = parse_options.get("parse_mode") or "default"
            stats["mineru_tier"] = parse_options.get("tier")
            stats["ocr_mode"] = parse_options.get("ocr_mode")
        _write_parse_quality_meta(db, book_id, stats)
        return stats


def _write_parse_quality_meta(db: Session, book_id: UUID, stats: dict[str, Any]) -> None:
    book = db.get(Book, book_id)
    if book is None:
        return
    meta = dict(book.knowledge_meta or {})
    meta["parse"] = {
        "parse_mode": stats.get("parse_mode") or "default",
        "parse_quality": stats.get("parse_quality"),
        "code_blocks": stats.get("code_blocks"),
        "code_block_ratio": stats.get("code_block_ratio"),
        "blocks": stats.get("blocks"),
        "chapters": stats.get("chapters"),
        "mineru_tier": stats.get("mineru_tier"),
        "ocr_mode": stats.get("ocr_mode"),
        "pua_blocks": stats.get("pua_blocks"),
    }
    pua_blocks = int(stats.get("pua_blocks") or 0)
    if pua_blocks:
        # Private-use glyphs left after normalization mean an undecodable font
        # subset: digits/symbols in those blocks are unreadable by any model.
        meta["parse"]["unicode_warning"] = (
            f"{pua_blocks} blocks still contain private-use glyphs"
        )
    book.knowledge_meta = meta
    db.add(book)
    db.commit()


def _items_from_structured_content(payload: Any) -> list[dict[str, Any]]:
    """Best-effort flatten of MinerU structured_content.json variants."""
    items: list[dict[str, Any]] = []

    def walk(node: Any, page_hint: int | None = None) -> None:
        if isinstance(node, list):
            for child in node:
                walk(child, page_hint)
            return
        if not isinstance(node, dict):
            return

        page = node.get("page_idx", node.get("page_number", page_hint))
        children = (
            node.get("children")
            or node.get("blocks")
            or node.get("content")
            or node.get("paras")
            or node.get("elements")
        )
        raw_type = node.get("type") or node.get("block_type") or node.get("category")
        flat_text = ""
        for k in ("text", "content", "latex", "html", "md", "title"):
            val = node.get(k)
            if isinstance(val, str) and val.strip():
                flat_text = val
                break
            if isinstance(val, list):
                flat_text = _flatten_content_spans(val)
                if flat_text.strip():
                    break
        has_text = bool(flat_text.strip())
        is_empty_formula = (
            isinstance(raw_type, str)
            and raw_type.lower() in {"equation", "formula"}
            and (node.get("image_source") or node.get("image_path"))
        )
        is_image = (
            isinstance(raw_type, str)
            and raw_type.lower() in {"image", "figure"}
            and (node.get("image_source") or node.get("image_path"))
        )
        if (has_text or is_empty_formula or is_image) and raw_type:
            item = dict(node)
            if page is not None and "page_idx" not in item and "page_number" not in item:
                item["page_idx"] = page
            if flat_text and not isinstance(item.get("text"), str):
                item["text"] = flat_text
            if "text" not in item and isinstance(node.get("title"), str):
                item["text"] = node["title"]
                item.setdefault("type", "heading")
            if is_image and not (item.get("text") or "").strip():
                src = node.get("image_source") or node.get("image_path") or ""
                item["text"] = f"[图片] {src}".strip()
            items.append(item)
        elif has_text and not raw_type:
            item = {
                "type": "paragraph",
                "text": flat_text,
            }
            if page is not None:
                item["page_idx"] = page
            items.append(item)

        if isinstance(children, list):
            walk(children, page if isinstance(page, int) else page_hint)
        elif isinstance(children, dict):
            walk(children, page if isinstance(page, int) else page_hint)

        for key in ("pdf_info", "pages", "sections", "body"):
            if key in node:
                walk(node[key], page if isinstance(page, int) else page_hint)

    walk(payload)
    return items


def _items_from_markdown_headings(markdown_text: str) -> list[dict[str, Any]]:
    """Split markdown into heading/paragraph items when structured JSON is absent."""
    items: list[dict[str, Any]] = []
    buffer: list[str] = []

    def flush_paragraph() -> None:
        nonlocal buffer
        text = "\n".join(buffer).strip()
        buffer = []
        if text:
            items.append({"type": "paragraph", "text": text})

    for line in markdown_text.splitlines():
        if line.startswith("#"):
            flush_paragraph()
            level = len(line) - len(line.lstrip("#"))
            title = line.lstrip("#").strip() or "Untitled"
            items.append({"type": "heading", "text": title, "text_level": min(level, 6)})
        else:
            buffer.append(line)
    flush_paragraph()
    return items


def _persist_markdown_fallback(
    db: Session,
    *,
    book_id: UUID,
    markdown_text: str,
    preserve_toc: bool = False,
) -> dict[str, int]:
    if preserve_toc:
        root = db.scalar(
            select(Chapter)
            .where(Chapter.book_id == book_id, Chapter.level == 0)
            .order_by(Chapter.order_index.asc())
            .limit(1)
        )
        if root is None:
            root = db.scalar(
                select(Chapter)
                .where(Chapter.book_id == book_id, Chapter.parent_id.is_(None))
                .order_by(Chapter.order_index.asc())
                .limit(1)
            )
        if root is None:
            preserve_toc = False
    if not preserve_toc:
        root = Chapter(
            book_id=book_id,
            parent_id=None,
            title="全文",
            level=1,
            order_index=0,
        )
        db.add(root)
        db.flush()
    block = DocumentBlock(
        book_id=book_id,
        chapter_id=root.id,
        block_type=BlockType.PARAGRAPH.value,
        content=normalize_block_text(markdown_text) or "(empty parse result)",
        page_number=None,
        order_index=0,
        source_metadata={"fallback": True},
    )
    db.add(block)
    db.commit()
    chapter_count = (
        int(
            db.scalar(select(func.count()).select_from(Chapter).where(Chapter.book_id == book_id))
            or 1
        )
        if preserve_toc
        else 1
    )
    return {"chapters": chapter_count, "blocks": 1, "fallback": 1, "code_blocks": 0}


def _persist_content_list(
    db: Session,
    *,
    book_id: UUID,
    items: list[dict[str, Any]],
    markdown_text: str,
    artifact_keys: dict[str, str] | None = None,
    artifact_prefix: str | None = None,
    preserve_toc: bool = False,
    skip_mineru_images: bool = False,
) -> dict[str, int]:
    items = promote_epub_style_headings(items)

    if preserve_toc:
        root = db.scalar(
            select(Chapter)
            .where(Chapter.book_id == book_id, Chapter.level == 0)
            .order_by(Chapter.order_index.asc())
            .limit(1)
        )
        if root is None:
            root = db.scalar(
                select(Chapter)
                .where(Chapter.book_id == book_id, Chapter.parent_id.is_(None))
                .order_by(Chapter.order_index.asc())
                .limit(1)
            )
        if root is None:
            preserve_toc = False

    if not preserve_toc:
        root = Chapter(
            book_id=book_id,
            parent_id=None,
            title="根目录",
            level=0,
            order_index=0,
        )
        db.add(root)
        db.flush()

    stack: list[tuple[int, Chapter]] = [(0, root)]
    current_chapter = root
    chapter_count = 1 if not preserve_toc else int(
        db.scalar(select(func.count()).select_from(Chapter).where(Chapter.book_id == book_id))
        or 1
    )
    block_count = 0
    order_index = 0
    image_blocks = 0
    text_blocks = 0
    code_blocks = 0
    pua_blocks = 0
    text_samples: list[str] = []

    for item in items:
        raw_type = item.get("type") or item.get("block_type") or item.get("category")
        block_type = _map_block_type(str(raw_type) if raw_type is not None else None)
        text = _extract_text(item)
        page_number = item.get("page_idx")
        if page_number is None:
            page_number = item.get("page_number")
        if isinstance(page_number, int):
            # MinerU often uses 0-based page_idx
            page_number = page_number + 1 if page_number >= 0 else page_number

        bbox = item.get("bbox") or item.get("poly")
        meta = {k: v for k, v in item.items() if k not in {"text", "content", "bbox", "poly"}}
        if item.get("language"):
            meta["language"] = item.get("language")
        if item.get("code_promoted"):
            meta["code_promoted"] = item.get("code_promoted")
        if block_type == BlockType.IMAGE.value:
            image_blocks += 1
            # DocLayout owns figures: count for scanned heuristics, do not persist scraps.
            if skip_mineru_images:
                continue
            from backend.services.book_images import bind_storage_paths_on_persist

            meta = bind_storage_paths_on_persist(
                artifact_keys=artifact_keys,
                artifact_prefix=artifact_prefix,
                meta=meta,
            )
        elif block_type == BlockType.CODE.value:
            code_blocks += 1
        elif block_type in {
            BlockType.PARAGRAPH.value,
            BlockType.HEADING.value,
            BlockType.LIST.value,
            BlockType.CAPTION.value,
            BlockType.FOOTNOTE.value,
        }:
            text_blocks += 1
            cleaned = (text or "").strip()
            if cleaned:
                text_samples.append(cleaned[:120])
                # Text is already normalized: leftover PUA means an unmapped
                # font subset (digits or symbols we cannot decode yet).
                if has_pua(cleaned):
                    pua_blocks += 1

        if block_type == BlockType.HEADING.value and not preserve_toc:
            level = _heading_level(item)
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = stack[-1][1] if stack else root
            title = text.strip() or f"章节 {chapter_count}"
            chapter = Chapter(
                book_id=book_id,
                parent_id=parent.id,
                title=title[:1024],
                level=level,
                order_index=chapter_count,
                page_start=page_number if isinstance(page_number, int) else None,
            )
            db.add(chapter)
            db.flush()
            stack.append((level, chapter))
            current_chapter = chapter
            chapter_count += 1

            block = DocumentBlock(
                book_id=book_id,
                chapter_id=chapter.id,
                block_type=BlockType.HEADING.value,
                content=title,
                page_number=page_number if isinstance(page_number, int) else None,
                bbox=bbox,
                coord_system="mineru",
                order_index=order_index,
                source_metadata=meta,
            )
            db.add(block)
            order_index += 1
            block_count += 1
            continue

        # preserve_toc: headings are content blocks; hang by page after persist
        block = DocumentBlock(
            book_id=book_id,
            chapter_id=current_chapter.id if not preserve_toc else root.id,
            block_type=block_type,
            content=text if block_type != BlockType.HEADING.value else (text.strip() or "Untitled"),
            page_number=page_number if isinstance(page_number, int) else None,
            bbox=bbox,
            coord_system="mineru",
            order_index=order_index,
            source_metadata=meta,
        )
        db.add(block)
        order_index += 1
        block_count += 1

    if block_count == 0 and markdown_text:
        db.add(
            DocumentBlock(
                book_id=book_id,
                chapter_id=root.id,
                block_type=BlockType.PARAGRAPH.value,
                content=normalize_block_text(markdown_text),
                order_index=0,
                source_metadata={"fallback": True, "reason": "empty_content_list"},
            )
        )
        block_count = 1

    db.commit()
    unique_texts = len({t for t in text_samples if t})
    spam_hits = sum(1 for t in text_samples if _looks_like_spam_text(t))
    return {
        "chapters": chapter_count,
        "blocks": block_count,
        "fallback": 0,
        # image_blocks = MinerU image candidates (even when skip_mineru_images skips persist)
        "image_blocks": image_blocks,
        "mineru_images_skipped": bool(skip_mineru_images),
        "text_blocks": text_blocks,
        "code_blocks": code_blocks,
        "unique_texts": unique_texts,
        "spam_hits": spam_hits,
        "pua_blocks": pua_blocks,
    }


_SPAM_MARKERS = (
    "客服",
    "手续费",
    "赔偿差价",
    "期货开户",
    "零佣金",
    "QQ/微信",
    "QQ:",
    "微信:",
    "加微信",
    "扫码加",
    "代考",
    "包过",
)


def _looks_like_spam_text(text: str) -> bool:
    value = text or ""
    return any(marker in value for marker in _SPAM_MARKERS)


def should_force_scanned_ocr(stats: dict[str, Any], *, pdf_bytes_len: int = 0) -> bool:
    """Detect scanned PDFs whose text layer is empty/spam while pages are images."""
    blocks = int(stats.get("blocks") or 0)
    if blocks <= 5:
        return True

    image_blocks = int(stats.get("image_blocks") or 0)
    text_blocks = int(stats.get("text_blocks") or 0)
    unique_texts = int(stats.get("unique_texts") or 0)
    spam_hits = int(stats.get("spam_hits") or 0)

    image_ratio = (image_blocks / blocks) if blocks else 0.0
    spam_ratio = (spam_hits / text_blocks) if text_blocks else 0.0
    unique_ratio = (unique_texts / text_blocks) if text_blocks else 1.0

    # Full-page scans + junk/repeated text layer (common in pirated scan PDFs).
    if image_ratio >= 0.35 and text_blocks > 0 and (spam_ratio >= 0.5 or unique_ratio <= 0.08):
        return True
    if image_ratio >= 0.6 and text_blocks <= max(20, image_blocks // 10):
        return True
    if (
        pdf_bytes_len > 5 * 1024 * 1024
        and int(stats.get("chapters") or 0) <= 1
        and blocks < 20
    ):
        return True
    return False


def rebuild_chapters_from_blocks(db: Session, book_id: UUID) -> dict[str, int]:
    """
    Rebuild chapter tree from existing document_blocks without re-parsing.
    Preserves block rows (evidence.block_id stays valid); only chapter_id / heading
    promotions are updated.
    """
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    if not blocks:
        return {"chapters": 0, "blocks": 0, "promoted": 0}

    items: list[dict[str, Any]] = []
    for block in blocks:
        item: dict[str, Any] = {
            "type": block.block_type,
            "text": block.content or "",
        }
        if isinstance(block.source_metadata, dict):
            item.update(
                {
                    k: v
                    for k, v in block.source_metadata.items()
                    if k not in {"text", "content", "bbox", "poly"}
                }
            )
            item["type"] = block.block_type
            item["text"] = block.content or ""
        items.append(item)

    promoted_items = promote_epub_style_headings(items)
    # Count promotions against original block types (pre-ATX source list).
    promoted = sum(
        1
        for src, dst in zip(items, promoted_items)
        if str(src.get("type") or "").lower() not in {"heading", "title"}
        and str(dst.get("type") or "").lower() in {"heading", "title"}
    )

    for block in blocks:
        block.chapter_id = None
    db.flush()
    db.execute(delete(Chapter).where(Chapter.book_id == book_id))
    db.flush()

    root = Chapter(
        book_id=book_id,
        parent_id=None,
        title="根目录",
        level=0,
        order_index=0,
    )
    db.add(root)
    db.flush()

    stack: list[tuple[int, Chapter]] = [(0, root)]
    current_chapter = root
    chapter_count = 1

    for block, item in zip(blocks, promoted_items):
        raw_type = item.get("type") or item.get("block_type") or block.block_type
        block_type = _map_block_type(str(raw_type) if raw_type is not None else None)
        text = _extract_text(item) if item.get("text") is not None else (block.content or "")
        page_number = block.page_number

        if block_type == BlockType.HEADING.value:
            level = _heading_level(item)
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = stack[-1][1] if stack else root
            title = (text or "").strip() or f"章节 {chapter_count}"
            chapter = Chapter(
                book_id=book_id,
                parent_id=parent.id,
                title=title[:1024],
                level=level,
                order_index=chapter_count,
                page_start=page_number if isinstance(page_number, int) else None,
            )
            db.add(chapter)
            db.flush()
            stack.append((level, chapter))
            current_chapter = chapter
            chapter_count += 1

            block.block_type = BlockType.HEADING.value
            block.content = title
            block.chapter_id = chapter.id
            meta = dict(block.source_metadata or {})
            if item.get("heading_promoted"):
                meta["heading_promoted"] = item.get("heading_promoted")
            block.source_metadata = meta
            continue

        block.chapter_id = current_chapter.id

    db.commit()
    return {
        "chapters": chapter_count,
        "blocks": len(blocks),
        "promoted": promoted,
    }
