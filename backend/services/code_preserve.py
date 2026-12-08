"""Code-preserving parse helpers: fence promotion + bridge code snippets."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.enums import BlockType
from backend.models.chapter import DocumentBlock

FENCE_OPEN_RE = re.compile(r"^```([A-Za-z0-9_+\-]*)\s*$")
FENCE_CLOSE_RE = re.compile(r"^```\s*$")

CODE_LINE_HINTS = re.compile(
    r"[{};#]|#include\b|printf\b|scanf\b|std::|def\s+\w+\s*\(|class\s+\w+|"
    r"fn\s+\w+|func\s+\w+|=>|::|->|public\s+|private\s+|return\s+|int\s+\w+\s*\(|"
    r"void\s+\w+|struct\s+\w+|typedef\b|epoll_|socket\(|bind\(|listen\(|accept\(",
    re.IGNORECASE,
)


def preferred_code_preserve_tiers() -> list[str]:
    settings = get_settings()
    preferred = [settings.mineru_code_preserve_tier.strip().lower()]
    for part in (settings.mineru_code_preserve_tier_fallback or "").split(","):
        t = part.strip().lower()
        if t and t not in preferred:
            preferred.append(t)
    # Always allow flash last — many local MinerU kits are flash-only.
    if "flash" not in preferred:
        preferred.append("flash")
    return preferred


def pick_available_tier(
    requested: str | None,
    available: list[str] | None,
    *,
    prefer: list[str] | None = None,
) -> str:
    """Pick a MinerU tier that the server actually exposes."""
    avail = [a.lower() for a in (available or []) if a]
    req = (requested or "").strip().lower()
    if avail:
        if req and req in avail:
            return req
        for cand in prefer or preferred_code_preserve_tiers():
            if cand in avail:
                return cand
        return avail[0]
    # No discovery — keep request or fall back to flash.
    return req or "flash"


def resolve_parse_options(
    options: dict[str, Any] | None,
    *,
    available_tiers: list[str] | None = None,
) -> dict[str, Any]:
    """Normalize parse options; expand ``parse_mode=code_preserve`` into MinerU knobs."""
    settings = get_settings()
    opts = dict(options or {})
    mode = str(opts.get("parse_mode") or settings.mineru_default_parse_mode or "").strip().lower()
    aliases = {"code", "tutorial", "cs", "code-preserve", "code_preserve"}
    if mode in aliases:
        opts["parse_mode"] = "code_preserve"
        requested = opts.get("tier") or settings.mineru_code_preserve_tier
        opts["tier"] = pick_available_tier(
            str(requested) if requested else None,
            available_tiers,
            prefer=preferred_code_preserve_tiers(),
        )
        opts.setdefault("ocr_mode", settings.mineru_code_preserve_ocr_mode)
        opts["promote_fenced_code"] = True
        opts["promote_code_like_paragraphs"] = True
        opts["tier_requested"] = requested
    elif mode:
        opts["parse_mode"] = mode
        if opts.get("tier") and available_tiers is not None:
            opts["tier"] = pick_available_tier(str(opts.get("tier")), available_tiers)
    return opts


def is_code_preserve(options: dict[str, Any] | None) -> bool:
    opts = resolve_parse_options(options)
    return opts.get("parse_mode") == "code_preserve" or bool(opts.get("promote_fenced_code"))


def _looks_like_code(text: str) -> bool:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 3:
        return False
    hits = sum(1 for ln in lines if CODE_LINE_HINTS.search(ln))
    return (hits / len(lines)) >= 0.35


def split_fenced_segments(text: str) -> list[dict[str, Any]]:
    """
    Split a text blob into ordered paragraph/code segments.
    Preserves fenced blocks; optionally used before type mapping.
    """
    if not text or "```" not in text:
        cleaned = (text or "").strip()
        if not cleaned:
            return []
        if _looks_like_code(cleaned):
            return [{"type": "code", "text": cleaned, "language": None, "promoted": "heuristic"}]
        return [{"type": "paragraph", "text": cleaned}]

    items: list[dict[str, Any]] = []
    buf: list[str] = []
    in_fence = False
    lang: str | None = None

    def flush_para() -> None:
        nonlocal buf
        body = "\n".join(buf).strip()
        buf = []
        if not body:
            return
        if _looks_like_code(body):
            items.append(
                {"type": "code", "text": body, "language": None, "promoted": "heuristic"}
            )
        else:
            items.append({"type": "paragraph", "text": body})

    def flush_code() -> None:
        nonlocal buf, lang
        body = "\n".join(buf).rstrip("\n")
        buf = []
        if body.strip():
            items.append(
                {
                    "type": "code",
                    "text": body,
                    "language": lang or None,
                    "promoted": "fence",
                }
            )
        lang = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\n")
        stripped = line.strip()
        if not in_fence:
            m = FENCE_OPEN_RE.match(stripped)
            if m:
                flush_para()
                in_fence = True
                lang = (m.group(1) or "").strip() or None
                buf = []
                continue
            buf.append(line)
        else:
            if FENCE_CLOSE_RE.match(stripped) or stripped == "```":
                flush_code()
                in_fence = False
                continue
            buf.append(line)

    if in_fence:
        # Unclosed fence: still treat as code
        flush_code()
    else:
        flush_para()
    return items


def expand_content_items(
    items: list[dict[str, Any]],
    *,
    promote_fenced: bool = True,
    promote_code_like: bool = True,
) -> list[dict[str, Any]]:
    """Expand paragraph-like MinerU items so fenced/heuristic code become CODE items."""
    if not promote_fenced and not promote_code_like:
        return items

    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_type = str(
            item.get("type") or item.get("block_type") or item.get("category") or ""
        ).lower()
        if raw_type in {"code", "code_block", "listing", "source_code", "source"}:
            text = _item_text(item)
            meta = {**item, "type": "code", "text": text}
            if item.get("language") and "language" not in meta:
                meta["language"] = item.get("language")
            out.append(meta)
            continue
        if raw_type in {"title", "heading", "image", "figure", "table", "equation", "formula"}:
            out.append(item)
            continue

        text = _item_text(item)
        if not text.strip():
            out.append(item)
            continue

        if promote_fenced and "```" in text:
            segments = split_fenced_segments(text)
            for seg in segments:
                cloned = {k: v for k, v in item.items() if k not in {"text", "content", "type"}}
                cloned["type"] = seg["type"]
                cloned["text"] = seg["text"]
                if seg.get("language"):
                    cloned["language"] = seg["language"]
                if seg.get("promoted"):
                    cloned["code_promoted"] = seg["promoted"]
                out.append(cloned)
            continue

        if promote_code_like and raw_type in {
            "",
            "text",
            "plain_text",
            "paragraph",
            "list",
            "index",
        } and _looks_like_code(text):
            cloned = {k: v for k, v in item.items() if k not in {"type"}}
            cloned["type"] = "code"
            cloned["text"] = text
            cloned["code_promoted"] = "heuristic"
            out.append(cloned)
            continue

        out.append(item)
    return out


def _item_text(item: dict[str, Any]) -> str:
    for key in ("text", "content", "html"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def items_from_markdown_with_code(markdown_text: str) -> list[dict[str, Any]]:
    """Markdown → heading/paragraph/code items (fences become CODE)."""
    items: list[dict[str, Any]] = []
    buffer: list[str] = []
    in_fence = False
    lang: str | None = None

    def flush_buffer() -> None:
        nonlocal buffer, in_fence, lang
        if in_fence:
            body = "\n".join(buffer).rstrip("\n")
            buffer = []
            if body.strip():
                items.append(
                    {
                        "type": "code",
                        "text": body,
                        "language": lang,
                        "code_promoted": "fence",
                    }
                )
            in_fence = False
            lang = None
            return
        text = "\n".join(buffer).strip()
        buffer = []
        if not text:
            return
        for seg in split_fenced_segments(text):
            items.append(seg if "type" in seg else {"type": "paragraph", "text": text})

    for line in markdown_text.splitlines():
        stripped = line.strip()
        if not in_fence and line.startswith("#") and not stripped.startswith("```"):
            flush_buffer()
            level = len(line) - len(line.lstrip("#"))
            title = line.lstrip("#").strip() or "Untitled"
            items.append({"type": "heading", "text": title, "text_level": min(level, 6)})
            continue
        if not in_fence:
            m = FENCE_OPEN_RE.match(stripped)
            if m:
                flush_buffer()
                in_fence = True
                lang = (m.group(1) or "").strip() or None
                buffer = []
                continue
            buffer.append(line)
        else:
            if FENCE_CLOSE_RE.match(stripped) or stripped == "```":
                body = "\n".join(buffer).rstrip("\n")
                buffer = []
                in_fence = False
                if body.strip():
                    items.append(
                        {
                            "type": "code",
                            "text": body,
                            "language": lang,
                            "code_promoted": "fence",
                        }
                    )
                lang = None
                continue
            buffer.append(line)
    flush_buffer()
    return items


def compute_code_quality(stats: dict[str, Any]) -> dict[str, Any]:
    blocks = max(1, int(stats.get("blocks") or 0))
    code_blocks = int(stats.get("code_blocks") or 0)
    ratio = code_blocks / blocks
    quality = "ok"
    if code_blocks == 0:
        quality = "code_sparse"
    elif ratio < 0.01 and blocks > 80:
        quality = "code_sparse"
    elif ratio >= 0.03:
        quality = "code_rich"
    return {
        "parse_quality": quality,
        "code_blocks": code_blocks,
        "code_block_ratio": round(ratio, 4),
    }


def collect_code_snippets(
    db: Session,
    book_id: UUID,
    *,
    chapter_ids: list[UUID] | None = None,
    near_block_ids: list[UUID] | None = None,
    max_snippets: int = 12,
    max_chars_each: int = 1200,
    max_total_chars: int = 4000,
) -> list[dict[str, Any]]:
    """Collect CODE document blocks for TOPC grounding (verbatim, not summarized)."""
    selected: list[DocumentBlock] = []
    seen: set[UUID] = set()

    def _take(rows: list[DocumentBlock]) -> None:
        for b in rows:
            if b.id in seen:
                continue
            content = (b.content or "").strip()
            if len(content) < 8:
                continue
            seen.add(b.id)
            selected.append(b)

    if chapter_ids:
        rows = list(
            db.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.chapter_id.in_(chapter_ids),
                    DocumentBlock.block_type == BlockType.CODE.value,
                )
                .order_by(DocumentBlock.order_index.asc())
                .limit(max_snippets * 3)
            ).all()
        )
        _take(rows)

    if near_block_ids:
        anchors = list(
            db.scalars(
                select(DocumentBlock).where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.id.in_(near_block_ids),
                )
            ).all()
        )
        for a in anchors:
            if a.block_type == BlockType.CODE.value:
                _take([a])
            if a.chapter_id is None:
                continue
            order = a.order_index or 0
            neigh = list(
                db.scalars(
                    select(DocumentBlock)
                    .where(
                        DocumentBlock.book_id == book_id,
                        DocumentBlock.chapter_id == a.chapter_id,
                        DocumentBlock.block_type == BlockType.CODE.value,
                        DocumentBlock.order_index >= order - 2,
                        DocumentBlock.order_index <= order + 2,
                    )
                    .order_by(DocumentBlock.order_index.asc())
                ).all()
            )
            _take(neigh)

    if not selected and not chapter_ids:
        # Book-wide fallback (small budget)
        rows = list(
            db.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.block_type == BlockType.CODE.value,
                )
                .order_by(DocumentBlock.order_index.asc())
                .limit(max_snippets)
            ).all()
        )
        _take(rows)

    snippets: list[dict[str, Any]] = []
    used = 0
    for b in selected:
        if len(snippets) >= max_snippets:
            break
        content = (b.content or "").strip()
        if len(content) > max_chars_each:
            content = content[:max_chars_each] + "\n…(truncated)"
        if used + len(content) > max_total_chars:
            remain = max_total_chars - used
            if remain < 80:
                break
            content = content[:remain] + "\n…(truncated)"
        meta = b.source_metadata if isinstance(b.source_metadata, dict) else {}
        lang = meta.get("language") or meta.get("lang") or meta.get("code_language")
        snippets.append(
            {
                "block_id": b.id,
                "chapter_id": b.chapter_id,
                "page_number": b.page_number,
                "language": lang,
                "content": content,
                "order_index": b.order_index,
                "promoted": meta.get("code_promoted"),
            }
        )
        used += len(content)
    return snippets
