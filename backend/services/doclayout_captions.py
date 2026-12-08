"""Fill DocLayout figure names from parse-stage text (not DocLayout OCR).

DocLayout only crops figures and may read PDF text-layer captions.
Scanned books (empty text layer) leave caption empty — this step attaches
图号/图名 from MinerU / DeepSeek OCR CAPTION or nearby text blocks.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.enums import BlockType
from backend.models.chapter import DocumentBlock

_FIG_LINE = re.compile(
    r"(图\s*[\d０-９]+(?:\s*[-–—・.．]\s*[\d０-９]+)?|"
    r"Figure\s*[\d]+(?:\s*[-–—.]\s*[\d]+)?)\s*(.*)$",
    flags=re.IGNORECASE | re.DOTALL,
)


def _parse_figure_caption(text: str) -> dict[str, str]:
    t = (text or "").strip()
    out = {"caption_text": t, "figure_id": "", "figure_title": ""}
    if not t:
        return out
    m = _FIG_LINE.search(t)
    if m:
        out["figure_id"] = re.sub(r"\s+", "", m.group(1))
        out["figure_title"] = " ".join((m.group(2) or "").split())
        return out
    out["figure_title"] = " ".join(t.split())
    return out


def _has_usable_caption(meta: dict[str, Any]) -> bool:
    if str(meta.get("caption_text") or "").strip():
        return True
    aux = meta.get("teaching_aux") if isinstance(meta.get("teaching_aux"), dict) else {}
    if str(aux.get("figure_title") or "").strip() or str(aux.get("figure_id") or "").strip():
        return True
    caps = meta.get("captions")
    if isinstance(caps, list) and any(str(x).strip() for x in caps):
        return True
    return False


def _candidate_lines(blocks: list[DocumentBlock]) -> list[tuple[int, str]]:
    """(order_index, text) caption-like lines from parse OCR/MinerU blocks."""
    out: list[tuple[int, str]] = []
    for b in blocks:
        text = (b.content or "").strip()
        if len(text) < 2:
            continue
        bt = (b.block_type or "").lower()
        if bt == BlockType.CAPTION.value:
            out.append((int(b.order_index or 0), text))
            continue
        # same-page prose that looks like a figure title
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if "图" in line or re.search(r"figure\s*\d", line, re.I):
                if len(line) <= 200:
                    out.append((int(b.order_index or 0), line))
    return out


def enrich_doclayout_figure_names_from_parse(
    db: Session,
    book_id: UUID,
) -> dict[str, Any]:
    """Attach missing DocLayout captions from parse-stage text/OCR blocks."""
    images = list(
        db.scalars(
            select(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.block_type == BlockType.IMAGE.value,
            )
            .order_by(DocumentBlock.page_number.asc(), DocumentBlock.order_index.asc())
        ).all()
    )
    if not images:
        return {"ok": True, "updated": 0, "skipped": 0, "candidates": 0}

    need = [
        b
        for b in images
        if (b.source_metadata or {}).get("extractor") == "doclayout"
        and not _has_usable_caption(dict(b.source_metadata or {}))
    ]
    if not need:
        return {"ok": True, "updated": 0, "skipped": len(images), "candidates": 0}

    pages = {b.page_number for b in need if b.page_number is not None}
    text_blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.block_type != BlockType.IMAGE.value,
                DocumentBlock.page_number.in_(list(pages)) if pages else True,
            )
            .order_by(DocumentBlock.page_number.asc(), DocumentBlock.order_index.asc())
        ).all()
    )
    by_page: dict[int | None, list[DocumentBlock]] = {}
    for tb in text_blocks:
        by_page.setdefault(tb.page_number, []).append(tb)

    used_lines: set[tuple[int | None, str]] = set()
    updated = 0
    for img in need:
        cands = _candidate_lines(by_page.get(img.page_number, []))
        if not cands:
            continue
        img_ord = int(img.order_index or 0)
        # Prefer caption just after / nearest to the figure order.
        cands_sorted = sorted(cands, key=lambda x: (abs(x[0] - img_ord), x[0]))
        chosen = None
        for ord_i, line in cands_sorted:
            key = (img.page_number, line)
            if key in used_lines:
                continue
            chosen = line
            used_lines.add(key)
            break
        if not chosen:
            continue
        parsed = _parse_figure_caption(chosen)
        meta = dict(img.source_metadata or {})
        meta["caption_text"] = parsed["caption_text"]
        meta["caption"] = parsed["caption_text"]
        meta["captions"] = [parsed["caption_text"]]
        meta["caption_text_source"] = "parse_stage"
        aux = dict(meta.get("teaching_aux") or {})
        if parsed["figure_id"]:
            aux["figure_id"] = parsed["figure_id"]
        if parsed["figure_title"]:
            aux["figure_title"] = parsed["figure_title"]
        meta["teaching_aux"] = aux
        img.source_metadata = meta
        img.content = f"[图片] {parsed['caption_text']}".strip()
        db.add(img)
        updated += 1

    if updated:
        db.commit()
    return {
        "ok": True,
        "updated": updated,
        "skipped": len(images) - updated,
        "candidates": len(need),
    }


__all__ = ["enrich_doclayout_figure_names_from_parse"]
