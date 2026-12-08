"""TOC-guided chapter tree rebuild (scanned PDF friendly)."""

from __future__ import annotations

import io
import json
import logging
import re
import statistics
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.adapters.deepseek_ocr.client import DeepSeekOcrError, get_deepseek_ocr_client
from backend.core import minio_client
from backend.core.config import get_settings
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.schemas.toc_guide import (
    TocAnchor,
    TocApplyResult,
    TocDraft,
    TocDraftUpdate,
    TocEntry,
)
from backend.services.document import get_active_book

logger = logging.getLogger(__name__)

_PAGE_RANGE_RE = re.compile(r"^\s*(\d+)\s*(?:-\s*(\d+))?\s*$")


class TocGuideError(ValueError):
    pass


def _load_book_pdf_bytes(book: Book) -> tuple[bytes, str]:
    if book.file is None:
        raise TocGuideError("书籍文件不存在")
    obj = minio_client.get_object(book.file.storage_path)
    try:
        data = obj.read()
    finally:
        obj.close()
        obj.release_conn()
    name = book.file.filename or "book.pdf"
    return data, name


def parse_pdf_page_spec(spec: str, *, total_pages: int) -> list[int]:
    """Parse '5-12' or '5,6,8-10' into 1-based PDF page numbers."""
    pages: set[int] = set()
    raw = (spec or "").strip()
    if not raw:
        raise TocGuideError("请指定目录 PDF 页范围，例如 5-12")
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        m = _PAGE_RANGE_RE.match(part)
        if not m:
            raise TocGuideError(f"无法解析页码片段: {part}")
        start = int(m.group(1))
        end = int(m.group(2) or start)
        if start > end:
            start, end = end, start
        if start < 1 or end > total_pages:
            raise TocGuideError(f"页码越界: {start}-{end}（全书 {total_pages} 页）")
        pages.update(range(start, end + 1))
    if not pages:
        raise TocGuideError("目录页范围为空")
    return sorted(pages)


def extract_pdf_pages(pdf_bytes: bytes, pages_1based: list[int]) -> bytes:
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for p in pages_1based:
        writer.add_page(reader.pages[p - 1])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _norm_title(title: str) -> str:
    t = (title or "").strip()
    t = t.replace("\u3000", "").replace(" ", "")
    t = re.sub(r"[．.、:：\-—_]+", "", t)
    return t.lower()


def _ocr_pages_to_text(pages: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for i, page in enumerate(pages):
        text = page.get("text") or ""
        if isinstance(text, str) and text.strip():
            chunks.append(f"--- OCR page {i + 1} ---\n{text.strip()}")
    return "\n\n".join(chunks)


_REF_BLOCK_RE = re.compile(r"<｜ref｜>.*?<｜/ref｜>", re.DOTALL)
_BOX_BLOCK_RE = re.compile(r"<｜box｜>.*?<｜/box｜>", re.DOTALL)
_ANY_SPECIAL_TOKEN_RE = re.compile(r"<｜[^｜]*｜>")
# DeepSeek OCR often returns the printed TOC as one HTML <table>; flatten it
# to "标题 页码" lines, otherwise the whole page collapses into a single entry.
_HTML_TABLE_RE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_HTML_TR_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_HTML_CELL_RE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PAGE_TAIL_RE = re.compile(
    r"(?P<title>.+?)(?:\s*(?:…+|\.{2,}|·{2,}|…)\s*|\s+)(?P<page>\d{1,4})\s*$"
)
_PART_RE = re.compile(r"^(第\s*[一二三四五六七八九十百零〇\d]+\s*[部分篇卷编])")
_CHAPTER_RE = re.compile(r"^(第\s*[一二三四五六七八九十百零〇\d]+\s*章)")
_SECTION_RE = re.compile(r"^(\d+(?:\.\d+)+)\b")
# OCR often renders "11.2" as "11,2" / "11．2" / "11、2"
_DOTTED_SECTION_RE = re.compile(r"^(\d+)\s*[.．,，、]\s*(\d+)\b")
# Top-level numbered chapters without "第N章": "1 创建型模式", "0 引言"
_TOP_NUMBERED_RE = re.compile(r"^(\d+)\s+\S")


def _flatten_html_tables(text: str) -> str:
    """Turn OCR HTML ``<table>`` blocks into one ``标题 页码`` line per row."""

    def _repl(match: re.Match) -> str:
        rows: list[str] = []
        for tr in _HTML_TR_RE.findall(match.group(0)):
            cells = [
                re.sub(r"\s+", " ", _HTML_TAG_RE.sub(" ", cell)).strip()
                for cell in _HTML_CELL_RE.findall(tr)
            ]
            cells = [c for c in cells if c]
            if not cells:
                continue
            if len(cells) >= 2 and re.fullmatch(r"\d{1,4}", cells[-1]):
                rows.append(f"{' '.join(cells[:-1])} {cells[-1]}")
            else:
                rows.append(" ".join(cells))
        if not rows:
            return "\n"
        return "\n" + "\n".join(rows) + "\n"

    return _HTML_TABLE_RE.sub(_repl, text or "")


def _clean_ocr_layout_markup(ocr_text: str) -> str:
    """Strip DeepSeek OCR layout tokens into plain TOC lines."""
    text = ocr_text or ""
    text = _flatten_html_tables(text)
    text = _REF_BLOCK_RE.sub("", text)
    text = _BOX_BLOCK_RE.sub("", text)
    text = _ANY_SPECIAL_TOKEN_RE.sub("", text)
    text = text.replace("\u3000", " ")
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        # OCR markdown headings: "# 目录" / "## 一、xxx"
        line = re.sub(r"^#+\s*", "", line).strip()
        if not line:
            continue
        if line.startswith("--- OCR") or re.fullmatch(r"OCR page \d+", line):
            continue
        if line in {"目录", "目 录"} or re.fullmatch(r"目录\d*", line) or re.fullmatch(
            r"\d+\s*目录", line
        ):
            continue
        # "目录 5" style printed page for the TOC page itself
        if _PAGE_TAIL_RE.match(line):
            tail = _PAGE_TAIL_RE.match(line)
            if tail and re.fullmatch(r"目\s*录", tail.group("title").strip()):
                continue
        lines.append(line)
    # Merge broken titles: trailing '/' or numbered heading + short continuation
    merged: list[str] = []
    i = 0
    while i < len(lines):
        cur = lines[i]
        while i + 1 < len(lines):
            nxt = lines[i + 1]
            nxt_title = nxt
            m = _PAGE_TAIL_RE.match(nxt)
            if m:
                nxt_title = m.group("title").strip(" .．…·")
            if cur.endswith("/"):
                cur = cur.rstrip("/") + nxt
                i += 1
                continue
            # "8.9 …入侵检测" + "系统……424"
            if (
                _looks_like_toc_heading(cur)
                and not _PAGE_TAIL_RE.match(cur)
                and _is_title_continuation(cur, nxt_title)
            ):
                cur = cur + nxt
                i += 1
                continue
            break
        i += 1
        merged.append(cur)
    return "\n".join(merged)


def _section_number_prefix(title: str) -> str | None:
    t = (title or "").strip()
    m = _SECTION_RE.match(t)
    if m:
        return m.group(1)
    m = _DOTTED_SECTION_RE.match(t)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    m = _TOP_NUMBERED_RE.match(t)
    if m:
        return m.group(1)
    return None


def _guess_level(title: str) -> int:
    t = title.strip()
    if _PART_RE.match(t):
        return 1
    if _CHAPTER_RE.match(t):
        return 2
    if _TOP_NUMBERED_RE.match(t) and not _SECTION_RE.match(t) and not _DOTTED_SECTION_RE.match(t):
        return 2
    prefix = _section_number_prefix(t)
    if prefix:
        # Count only numbering dots (8.9.1 → 2), ignore "802.11i"
        dots = prefix.count(".") + prefix.count("．")
        return min(6, 2 + max(1, dots))
    return 2


def _looks_like_toc_heading(title: str) -> bool:
    t = (title or "").strip()
    return bool(
        _PART_RE.match(t)
        or _CHAPTER_RE.match(t)
        or _section_number_prefix(t)
    )


def _is_title_continuation(prev_title: str, cur_title: str) -> bool:
    """True when cur is a broken tail of prev (e.g. 检测 / 系统)."""
    prev = (prev_title or "").strip()
    cur = (cur_title or "").strip()
    if not prev or not cur:
        return False
    if _looks_like_toc_heading(cur):
        return False
    # Never glue a new numbered item onto the previous heading.
    if re.match(r"^\d+", cur):
        return False
    if _is_junk_toc_title(cur):
        return False
    # Short Chinese/English fragment without its own numbering
    if len(cur) > 24:
        return False
    if not _looks_like_toc_heading(prev):
        return False
    # Strong signal: previous line had no page and ends mid-phrase
    if prev.endswith(("：", ":", "和", "与", "的", "、", "/", "（", "(")):
        return True
    # Or previous is a numbered heading and cur is a tiny leftover word
    if len(cur) <= 8 and _section_number_prefix(prev):
        return True
    return False


def _merge_broken_toc_entries(entries: list[TocEntry]) -> list[TocEntry]:
    out: list[TocEntry] = []
    for e in entries:
        if out and out[-1].print_page is None and _is_title_continuation(out[-1].title, e.title):
            prev = out[-1]
            # Chinese titles usually need no spacer; keep ASCII spacer if needed
            joiner = ""
            if prev.title[-1].isascii() and e.title[0].isascii() and not prev.title[-1].isspace():
                joiner = " "
            out[-1] = TocEntry(
                title=(prev.title + joiner + e.title)[:512],
                level=prev.level,
                print_page=e.print_page if e.print_page is not None else prev.print_page,
                pdf_page_start=prev.pdf_page_start,
                pdf_page_end=prev.pdf_page_end,
                anchor_matched=prev.anchor_matched,
            )
            continue
        out.append(e)
    return out


def _is_junk_toc_title(title: str) -> bool:
    t = (title or "").strip()
    if not t or re.fullmatch(r"\d+", t):
        return True
    if "二维码" in t or "广告" in t:
        return True
    # pirate PDF header ads
    if ("开户" in t or "手续费" in t) and ("QQ" in t or "微信" in t or "佣金" in t):
        return True
    if re.fullmatch(r"(图\s*){3,}", t):
        return True
    if re.fullmatch(r"Part\.?\s*\d*", t, re.I):
        return True
    if t in {
        "目录",
        "开始网络编程",
        "基于Linux的编程",
        "基于 Windows 的编程",
        "结束网络编程",
    }:
        return True
    # too little signal
    if len(_norm_title(t)) < 2:
        return True
    return False


def _pdf_page_index_from_dest(reader: Any, dest: Any) -> int | None:
    """Resolve a PDF dest/action to 0-based page index without pypdf Destination unpack bugs."""
    if dest is None:
        return None
    try:
        if hasattr(dest, "get_object"):
            dest = dest.get_object()
    except Exception:  # noqa: BLE001
        pass

    page_ref = None
    # Explicit destination array: [page, /XYZ|Fit, ...]
    if isinstance(dest, list) and dest:
        page_ref = dest[0]
    elif isinstance(dest, dict) or hasattr(dest, "get"):
        # GoTo action: {/S /GoTo /D [page ...]} or nested /Dest
        try:
            d = dest.get("/D")
        except Exception:  # noqa: BLE001
            d = None
        if d is not None:
            return _pdf_page_index_from_dest(reader, d)
        try:
            page_ref = dest.get("/Page")
        except Exception:  # noqa: BLE001
            page_ref = None
    if page_ref is None:
        return None
    try:
        if hasattr(page_ref, "get_object"):
            page_obj = page_ref.get_object()
        else:
            page_obj = page_ref
    except Exception:  # noqa: BLE001
        page_obj = page_ref

    idnum = getattr(getattr(page_ref, "indirect_reference", page_ref), "idnum", None)
    for i, page in enumerate(reader.pages):
        pref = getattr(page, "indirect_reference", None)
        if pref is not None and page_ref == pref:
            return i
        if idnum is not None and getattr(pref, "idnum", None) == idnum:
            return i
        try:
            if page_obj is not None and page.get_object() == page_obj:
                return i
        except Exception:  # noqa: BLE001
            continue
    return None


def _entries_from_pdf_outline(pdf_bytes: bytes) -> list[TocEntry]:
    """Build TOC from PDF bookmarks (common for ebooks without printed page nums).

    Avoids ``PdfReader.outline``: some PDFs use destinations like
    ``[page /XYZ x y null]`` that crash pypdf's Destination unpacker.
    Walk ``/Outlines`` manually instead.
    """
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        root = reader.trailer.get("/Root")
        if root is None:
            return []
        root_obj = root.get_object() if hasattr(root, "get_object") else root
        outlines = root_obj.get("/Outlines") if root_obj is not None else None
        if outlines is None:
            return []
        outlines_obj = outlines.get_object() if hasattr(outlines, "get_object") else outlines
        first = outlines_obj.get("/First") if outlines_obj is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("toc_guide: PDF outline unreadable: %s", exc)
        return []
    if first is None:
        return []

    entries: list[TocEntry] = []

    def walk(node_ref: Any, level: int) -> None:
        node = node_ref
        while node is not None:
            try:
                node = node.get_object() if hasattr(node, "get_object") else node
            except Exception:  # noqa: BLE001
                break
            title = str(node.get("/Title") or "").strip()
            if title and not _is_junk_toc_title(title):
                dest = node.get("/Dest")
                if dest is None:
                    action = node.get("/A")
                    dest = action
                page: int | None = None
                try:
                    idx = _pdf_page_index_from_dest(reader, dest)
                    if idx is not None:
                        page = int(idx) + 1
                except Exception:  # noqa: BLE001
                    page = None
                if page is not None and page < 1:
                    page = None
                lvl = _guess_level(title) if _looks_like_toc_heading(title) else level
                entries.append(
                    TocEntry(
                        title=title[:512],
                        level=max(1, min(6, int(lvl))),
                        print_page=None,
                        pdf_page_start=page,
                        pdf_page_end=None,
                    )
                )
            child = node.get("/First")
            if child is not None:
                walk(child, min(6, level + 1))
            node = node.get("/Next")

    try:
        walk(first, 2)
    except Exception as exc:  # noqa: BLE001
        logger.warning("toc_guide: PDF outline walk failed: %s", exc)
        return []
    return _merge_broken_toc_entries(entries)


def _merge_outline_pages_onto_entries(
    entries: list[TocEntry], outline: list[TocEntry]
) -> list[TocEntry]:
    """Attach pdf_page_start from outline when OCR titles lack print pages."""
    by_norm: dict[str, int] = {}
    for o in outline:
        if o.pdf_page_start is None:
            continue
        key = _norm_title(o.title)
        if key and key not in by_norm:
            by_norm[key] = int(o.pdf_page_start)
    if not by_norm:
        return entries
    out: list[TocEntry] = []
    for e in entries:
        start = e.pdf_page_start
        if start is None and e.print_page is None:
            start = by_norm.get(_norm_title(e.title))
        out.append(
            TocEntry(
                title=e.title,
                level=e.level,
                print_page=e.print_page,
                pdf_page_start=start,
                pdf_page_end=e.pdf_page_end,
                anchor_matched=e.anchor_matched,
            )
        )
    return out


_BODY_CHAPTER_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"^(M\d{2})\s*[:：]\s*(.+?)\s*$", re.M), 2),
    (re.compile(r"^(Lab\s*\d+)\s*[:：\-—–]+\s*(.+?)\s*$", re.M | re.I), 2),
    (re.compile(r"^(Capstone)\s*[:：\-—–]+\s*(.+?)\s*$", re.M | re.I), 2),
    (re.compile(r"^(Appendix\s+[A-Z])\s*[:：\-—–]*\s*(.+?)\s*$", re.M | re.I), 2),
    (re.compile(r"^(第\s*\d+\s*章[^\n]{0,80})$", re.M), 2),
    (re.compile(r"^(Chapter\s+\d+\b[^\n]{0,80})$", re.M | re.I), 2),
]


def _page_looks_like_toc_index(text: str) -> bool:
    """Detect TOC listing pages (no page numbers / multi-module index)."""
    raw = text or ""
    head = raw[:1200]
    if re.search(r"Table of Contents|目\s*录", head, re.I):
        return True
    mods = set(re.findall(r"\bM\d{2}\s*[:：]", raw))
    if len(mods) >= 3:
        return True
    # Continuation TOC pages: many short title-like lines, little prose
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) >= 12 and len(raw) < 1800:
        short = sum(1 for ln in lines if 3 <= len(ln) <= 90)
        if short / max(len(lines), 1) >= 0.7 and re.search(
            r"\bM\d{2}\b|Appendix\s+[A-Z]|Lab\s*\d+|Key Takeaways|For Engineers",
            raw,
            re.I,
        ):
            return True
    return False


def _entries_from_body_patterns(pdf_bytes: bytes) -> list[TocEntry]:
    """Scan PDF body for module/chapter headings when TOC has no page numbers.

    Works for structured manuals like *The RAG Book* (M01:, Lab 01:, Appendix A).
    Skips TOC-index pages that list many modules at once.
    """
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    seen_keys: set[str] = set()
    entries: list[TocEntry] = []

    for i, page in enumerate(reader.pages):
        page_no = i + 1
        text = page.extract_text() or ""
        if not text.strip():
            continue
        if _page_looks_like_toc_index(text):
            continue
        # Prefer top-of-page signal to avoid mid-page false positives
        head = "\n".join(text.splitlines()[:20])
        matched: TocEntry | None = None
        for pat, level in _BODY_CHAPTER_PATTERNS:
            m = pat.search(head)
            if not m:
                continue
            if m.lastindex and m.lastindex >= 2:
                title = f"{m.group(1).strip()} {m.group(2).strip()}".strip()
            else:
                title = m.group(1).strip()
            title = re.sub(r"\s+", " ", title)[:512]
            if _is_junk_toc_title(title):
                continue
            key = _norm_title(title)
            # Dedupe by module code prefix when present (M01 / Lab 01)
            code_m = re.match(r"(m\d{2}|lab\s*\d+|appendix\s*[a-z]|capstone|第\d+章|chapter\s*\d+)", key)
            dedupe = code_m.group(1) if code_m else key
            if dedupe in seen_keys:
                continue
            seen_keys.add(dedupe)
            matched = TocEntry(
                title=title,
                level=level,
                print_page=None,
                pdf_page_start=page_no,
                pdf_page_end=None,
            )
            break
        if matched is not None:
            entries.append(matched)

    return entries


def _heuristic_parse_toc(ocr_text: str) -> list[TocEntry]:
    cleaned = _clean_ocr_layout_markup(ocr_text)
    entries: list[TocEntry] = []
    for line in cleaned.splitlines():
        line = line.strip()
        if len(line) < 2:
            continue
        title = line
        print_page: int | None = None
        m = _PAGE_TAIL_RE.match(line)
        if m:
            title = m.group("title").strip(" .．…·")
            try:
                print_page = int(m.group("page"))
            except ValueError:
                print_page = None
        if _is_junk_toc_title(title):
            continue
        level = _guess_level(title)
        entries.append(TocEntry(title=title[:512], level=level, print_page=print_page))
    return _merge_broken_toc_entries(entries)


def _entries_from_llm_items(items: list[Any]) -> list[TocEntry]:
    entries: list[TocEntry] = []
    for item in items:
        if isinstance(item, str):
            title = item.strip()
            if title:
                entries.append(TocEntry(title=title, level=_guess_level(title)))
            continue
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()
        if not title:
            continue
        level = item.get("level")
        try:
            level_i = int(level) if level is not None else _guess_level(title)
        except (TypeError, ValueError):
            level_i = _guess_level(title)
        level_i = min(6, max(1, level_i))
        print_page = item.get("print_page")
        if print_page is None:
            print_page = item.get("page")
        pp: int | None
        try:
            pp = int(print_page) if print_page is not None else None
        except (TypeError, ValueError):
            pp = None
        entries.append(TocEntry(title=title[:512], level=level_i, print_page=pp))
    return entries


def _extract_json_object(text: str) -> Any:
    raw = (text or "").strip()
    if not raw:
        raise json.JSONDecodeError("empty", raw, 0)
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    brace = raw.find("{")
    bracket = raw.find("[")
    if brace < 0 and bracket < 0:
        raise json.JSONDecodeError("no json", raw, 0)
    if brace >= 0 and (bracket < 0 or brace < bracket):
        raw = raw[brace:]
        end = raw.rfind("}")
        if end >= 0:
            raw = raw[: end + 1]
    else:
        raw = raw[bracket:]
        end = raw.rfind("]")
        if end >= 0:
            raw = raw[: end + 1]
    return json.loads(raw)


def _structure_toc_with_llm(ocr_text: str) -> list[TocEntry]:
    cleaned = _clean_ocr_layout_markup(ocr_text)
    # Prefer deterministic parse when layout OCR is clear enough.
    heuristic = _heuristic_parse_toc(ocr_text)
    if len(heuristic) >= 5:
        logger.info("toc_guide: heuristic parsed %s entries", len(heuristic))
        return heuristic

    from backend.services.model_router import (
        ModelRouteExhausted,
        chat_with_failover,
        ensure_llm_ready_for_slot,
    )

    if not ensure_llm_ready_for_slot("toc_structure"):
        if heuristic:
            return heuristic
        raise TocGuideError("未配置可用 LLM（OmniRoute / DEEPSEEK），无法结构化目录")

    system = (
        "你是教材目录结构化助手。根据 OCR 出的目录页文字，提取章节条目。"
        "只输出 JSON 对象，格式："
        '{"entries":[{"title":"标题","level":2,"print_page":12}]}。'
        "level: 篇/部=1, 章=2, 节=3, 小节=4；无法判断时章=2、节=3。"
        "print_page 为目录上的印刷页码（整数）；没有页码则 null。"
        "忽略「目录」本身、页眉页脚、广告、二维码说明。"
        "保持目录原有顺序，标题尽量贴近原文。不要输出思考过程。"
    )
    payload = cleaned[:18000] if cleaned.strip() else ocr_text[:18000]
    user = f"目录 OCR 文本如下：\n\n{payload}"
    content = ""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        content, _model = chat_with_failover(
            "toc_structure",
            messages,
            temperature=0.1,
            max_tokens=8192,
            response_format={"type": "json_object"},
        )
    except Exception:
        try:
            content, _model = chat_with_failover(
                "toc_structure",
                messages,
                temperature=0.1,
                max_tokens=8192,
            )
        except ModelRouteExhausted as exc:
            if heuristic:
                logger.warning("toc_guide LLM exhausted, using heuristic: %s", exc)
                return heuristic
            raise TocGuideError(f"目录结构化 LLM 失败: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            if heuristic:
                logger.warning("toc_guide LLM failed, using heuristic: %s", exc)
                return heuristic
            raise TocGuideError(f"目录结构化 LLM 失败: {exc}") from exc

    try:
        raw = _extract_json_object(content)
    except json.JSONDecodeError as exc:
        if heuristic:
            logger.warning("toc_guide JSON parse failed, using heuristic: %s", exc)
            return heuristic
        raise TocGuideError(f"目录 JSON 解析失败: {exc}") from exc

    items = raw.get("entries") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        if heuristic:
            return heuristic
        raise TocGuideError("目录结构化结果缺少 entries 数组")

    entries = _entries_from_llm_items(items)
    if not entries:
        if heuristic:
            return heuristic
        raise TocGuideError("未能从目录页提取到任何章节条目")
    return entries


def get_toc_draft(book: Book) -> TocDraft:
    meta = dict(book.knowledge_meta or {})
    raw = meta.get("toc_guide") or {}
    if not isinstance(raw, dict):
        return TocDraft()
    try:
        return TocDraft.model_validate(raw)
    except Exception:
        return TocDraft()


def save_toc_draft(db: Session, book: Book, draft: TocDraft) -> TocDraft:
    meta = dict(book.knowledge_meta or {})
    meta["toc_guide"] = draft.model_dump(mode="json")
    book.knowledge_meta = meta
    db.add(book)
    db.commit()
    db.refresh(book)
    return draft


def analyze_toc(db: Session, book_id: UUID, toc_pdf_pages: str) -> TocDraft:
    book = get_active_book(db, book_id)
    pdf_bytes, filename = _load_book_pdf_bytes(book)
    from pypdf import PdfReader

    total = len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    spec = (toc_pdf_pages or "").strip()
    auto_mode = spec.lower() in {"", "auto", "body", "scan"}

    pages: list[int] = []
    if not auto_mode:
        pages = parse_pdf_page_spec(spec, total_pages=total)
        if len(pages) > 40:
            raise TocGuideError("目录页过多（>40），请缩小范围")

    outline_entries = _entries_from_pdf_outline(pdf_bytes)
    outline_paged = sum(1 for e in outline_entries if e.pdf_page_start is not None)
    body_entries = _entries_from_body_patterns(pdf_bytes)
    body_paged = sum(1 for e in body_entries if e.pdf_page_start is not None)

    client = get_deepseek_ocr_client()
    ocr_page_count = 0
    ocr_entries: list[TocEntry] = []
    source = "ocr"

    # Prefer solid PDF bookmarks first — many pirate PDFs have clear outlines but
    # OCR of header-heavy TOC pages produces prose/footer junk.
    use_outline_first = outline_paged >= 5
    if pages and client.health() and not use_outline_first:
        try:
            slice_pdf = extract_pdf_pages(pdf_bytes, pages)
            result = client.recognize(
                filename=f"{filename.rsplit('.', 1)[0]}_toc.pdf",
                data=slice_pdf,
                purpose="rich_layout_recognition",
                timeout_sec=max(180, get_settings().formula_enrich_timeout_sec),
            )
            ocr_page_count = int(result.page_count or 0)
            ocr_text = _ocr_pages_to_text(result.pages)
            if len(ocr_text.strip()) >= 20:
                ocr_entries = _structure_toc_with_llm(ocr_text)
        except DeepSeekOcrError as exc:
            logger.warning("toc_guide OCR failed book=%s: %s", book_id, exc)

    ocr_with_print = sum(1 for e in ocr_entries if e.print_page is not None)
    # Priority: solid PDF bookmarks > OCR printed TOC > body heading patterns.
    if use_outline_first:
        entries = outline_entries
        source = "pdf_outline"
        logger.info(
            "toc_guide: using PDF outline (%s entries, %s paged)",
            len(entries),
            outline_paged,
        )
    elif ocr_entries and ocr_with_print >= max(5, len(ocr_entries) // 3 or 1):
        entries = _merge_outline_pages_onto_entries(ocr_entries, outline_entries)
        source = "ocr+outline" if outline_paged else "ocr"
    elif body_paged >= 5:
        entries = body_entries
        source = "body_patterns"
        logger.info(
            "toc_guide: using body heading patterns (%s entries) for book=%s",
            len(entries),
            book_id,
        )
    elif ocr_entries:
        entries = _merge_outline_pages_onto_entries(ocr_entries, outline_entries)
        if body_paged:
            entries = _merge_outline_pages_onto_entries(entries, body_entries)
        source = "ocr"
    elif outline_entries:
        entries = outline_entries
        source = "pdf_outline"
    else:
        raise TocGuideError(
            "未能解析目录：无印刷页码、无 PDF 书签，正文也未扫到 M01/第N章 等标题。"
            "可填目录页再试，或目录页填 auto 仅扫正文结构。"
        )

    # Fill ends from next sibling start; keep existing pdf_page_start (outline) or print+0.
    ranged = _assign_page_ranges(entries, max_page=total, offset=0)
    draft = TocDraft(
        toc_pdf_pages=(spec or "auto"),
        entries=ranged,
        offset=0,
        anchors=[],
        status="draft",
        ocr_page_count=ocr_page_count or None,
        meta={
            "total_pdf_pages": total,
            "toc_page_list": pages,
            "toc_source": source,
            "outline_entries": len(outline_entries),
            "outline_paged": outline_paged,
            "body_pattern_entries": len(body_entries),
            "ocr_with_print": ocr_with_print,
            "auto_mode": auto_mode,
        },
    )
    return save_toc_draft(db, book, draft)


def update_toc_draft(db: Session, book_id: UUID, patch: TocDraftUpdate) -> TocDraft:
    book = get_active_book(db, book_id)
    draft = get_toc_draft(book)
    data = draft.model_dump(mode="json")
    updates = patch.model_dump(exclude_unset=True, mode="json")
    data.update(updates)
    if data.get("status") not in {"draft", "calibrated", "applied"}:
        data["status"] = "draft"
    new_draft = TocDraft.model_validate(data)
    return save_toc_draft(db, book, new_draft)


def _find_title_pdf_page(
    db: Session,
    book_id: UUID,
    title: str,
    *,
    min_page: int = 1,
) -> int | None:
    key = _norm_title(title)
    if len(key) < 2:
        return None
    is_chapter = bool(_CHAPTER_RE.match((title or "").strip()))
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.page_number.is_not(None),
                DocumentBlock.content.is_not(None),
                DocumentBlock.page_number >= min_page,
            )
            .order_by(DocumentBlock.page_number.asc())
            .limit(8000)
        ).all()
    )
    # score, page — lower is better
    candidates: list[tuple[int, int]] = []
    for b in blocks:
        content = (b.content or "").strip()
        if not content:
            continue
        # Skip long paragraphs: titles live in short / heading-like blocks
        if len(content) > 120 and (b.block_type or "").lower() != "heading":
            continue
        norm = _norm_title(content)
        if not norm:
            continue
        page = int(b.page_number)  # type: ignore[arg-type]
        btype = (b.block_type or "").lower()
        heading_bonus = -5 if btype == "heading" else 0
        if key == norm:
            return page
        if key in norm or norm in key:
            # Prefer near-equal length; reject loose substring in much longer text
            if max(len(norm), len(key)) > 0 and min(len(norm), len(key)) / max(len(norm), len(key)) < 0.45:
                continue
            score = abs(len(norm) - len(key)) + (0 if len(content) < 80 else 40) + heading_bonus
            candidates.append((score, page))
        elif (not is_chapter) and len(key) >= 6 and key[: min(10, len(key))] in norm and len(content) < 80:
            candidates.append((80 + abs(len(norm) - len(key)) + heading_bonus, page))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][1]


def _robust_offset(offsets: list[int], *, prefer: list[int] | None = None) -> int:
    """Median offset with outlier rejection; prefer chapter-level samples when enough."""
    primary = list(prefer or [])
    if len(primary) >= 3:
        base = int(statistics.median(primary))
        # Keep offsets close to chapter cluster (front-matter offset is usually small positive)
        clustered = [o for o in offsets if abs(o - base) <= 25]
        if len(clustered) >= 3:
            return int(statistics.median(clustered))
        return base
    if not offsets:
        return 0
    med = int(statistics.median(offsets))
    clustered = [o for o in offsets if abs(o - med) <= 30]
    if len(clustered) >= 3:
        return int(statistics.median(clustered))
    # Drop extreme negatives common when TOC/preface false-matches late chapters
    non_neg = [o for o in offsets if o >= -2]
    if non_neg:
        return int(statistics.median(non_neg))
    return med


def _assign_page_ranges(entries: list[TocEntry], *, max_page: int, offset: int) -> list[TocEntry]:
    out: list[TocEntry] = []
    for e in entries:
        start = e.pdf_page_start
        if start is None and e.print_page is not None:
            start = int(e.print_page) + offset
        out.append(
            TocEntry(
                title=e.title,
                level=e.level,
                print_page=e.print_page,
                pdf_page_start=start,
                pdf_page_end=e.pdf_page_end,
                anchor_matched=e.anchor_matched,
            )
        )

    # Backfill missing starts from the next known start (e.g. 「第N部分」无印刷页)
    for i in range(len(out) - 1, -1, -1):
        if out[i].pdf_page_start is not None:
            continue
        for j in range(i + 1, len(out)):
            if out[j].pdf_page_start is not None:
                out[i] = TocEntry(
                    title=out[i].title,
                    level=out[i].level,
                    print_page=out[i].print_page,
                    pdf_page_start=out[j].pdf_page_start,
                    pdf_page_end=None,
                    anchor_matched=False,
                )
                break

    # 止页 = 下一条同级/更高级的起页（跳过起页相同的条目）。
    # 应用划章时边界页归后一条（同级后写覆盖 / 更深子节优先）。
    for i, e in enumerate(out):
        if e.pdf_page_start is None:
            continue
        cur_start = int(e.pdf_page_start)
        end = max_page
        for j in range(i + 1, len(out)):
            nxt = out[j]
            if nxt.pdf_page_start is None:
                continue
            if nxt.level > e.level:
                continue
            nxt_start = int(nxt.pdf_page_start)
            # 同页并列的目录项（如 1.7.2 / 1.7.3）跳过，取真正翻页后的下一条
            if nxt_start <= cur_start:
                continue
            end = nxt_start
            break
        if end < cur_start:
            end = cur_start
        out[i] = TocEntry(
            title=e.title,
            level=e.level,
            print_page=e.print_page,
            pdf_page_start=e.pdf_page_start,
            pdf_page_end=end,
            anchor_matched=e.anchor_matched,
        )
    return out


def calibrate_toc(db: Session, book_id: UUID) -> TocDraft:
    book = get_active_book(db, book_id)
    draft = get_toc_draft(book)
    if not draft.entries:
        raise TocGuideError("请先分析目录或手动填写条目")

    max_page = int(
        db.scalar(
            select(func.max(DocumentBlock.page_number)).where(
                DocumentBlock.book_id == book_id
            )
        )
        or 0
    )
    if max_page <= 0:
        # fall back to PDF page count
        pdf_bytes, _ = _load_book_pdf_bytes(book)
        from pypdf import PdfReader

        max_page = len(PdfReader(io.BytesIO(pdf_bytes)).pages)

    toc_pages = list((draft.meta or {}).get("toc_page_list") or [])
    min_body_page = (max(toc_pages) + 1) if toc_pages else 1

    anchors: list[TocAnchor] = []
    offsets: list[int] = []
    chapter_offsets: list[int] = []
    kept: list[TocEntry] = []
    for e in draft.entries:
        if _is_junk_toc_title(e.title):
            continue
        kept.append(e)
        if e.print_page is None:
            continue
        pdf_hit = _find_title_pdf_page(db, book_id, e.title, min_page=min_body_page)
        if pdf_hit is None:
            continue
        off = int(pdf_hit) - int(e.print_page)
        offsets.append(off)
        anchors.append(
            TocAnchor(
                title=e.title,
                print_page=e.print_page,
                pdf_page=pdf_hit,
                offset=off,
            )
        )
        if _CHAPTER_RE.match((e.title or "").strip()):
            chapter_offsets.append(off)

    if offsets or chapter_offsets:
        offset = _robust_offset(offsets, prefer=chapter_offsets)
    elif draft.offset is not None:
        offset = int(draft.offset)
    else:
        offset = 0

    matched_titles = {a.title for a in anchors}
    # Plan: always derive pdf_page_start from print_page + global offset
    filled: list[TocEntry] = []
    for e in kept:
        start = (int(e.print_page) + offset) if e.print_page is not None else None
        if start is not None and start < 1:
            start = 1
        filled.append(
            TocEntry(
                title=e.title,
                level=e.level,
                print_page=e.print_page,
                pdf_page_start=start,
                pdf_page_end=None,
                anchor_matched=e.title in matched_titles,
            )
        )

    ranged = _assign_page_ranges(filled, max_page=max_page, offset=offset)
    new_draft = TocDraft(
        toc_pdf_pages=draft.toc_pdf_pages,
        entries=ranged,
        offset=offset,
        anchors=anchors,
        status="calibrated",
        ocr_page_count=draft.ocr_page_count,
        meta={
            **(draft.meta or {}),
            "max_page": max_page,
            "anchor_count": len(anchors),
        },
    )
    return save_toc_draft(db, book, new_draft)


_BODY_CHAPTER_RE = re.compile(
    r"^第\s*[0-9一二三四五六七八九十百零〇两]+\s*章"
    r"|^Chapter\s*[0-9IVXLC]+\b",
    re.IGNORECASE,
)


def _norm_chapter_title(title: str) -> str:
    t = re.sub(r"[\s\u3000]+", "", str(title or ""))
    t = re.sub(r"[…\.]{2,}\s*\d{1,4}$", "", t)
    # TOC index lines carry a trailing print page: "第18章 债券分析与估值 830"
    t = re.sub(r"\d{1,4}$", "", t) if re.search(r"[^\d]\d{1,4}$", t) else t
    return t.strip().lower()


def expand_chapters_from_body_headings(
    db: Session,
    book_id: UUID,
    *,
    reassign: bool = True,
) -> dict[str, int]:
    """Restore chapter-level nodes under coarse (part-only) TOC branches.

    Many Chinese textbooks only ship part-level PDF bookmarks (第五部分/第六部分…),
    and ``apply_toc`` used to replace the chapter tree with exactly those entries —
    so 第17章…第25章 vanished and book modules could only cover whole parts.
    Body headings still carry ``第N章`` lines, so promote them as children of the
    container whose page range contains them.
    """
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc())
        ).all()
    )
    if not chapters:
        return {"added": 0, "candidates": 0, "filled": 0}

    root_id = next((c.id for c in chapters if c.level == 0), None)
    if root_id is None:
        return {"added": 0, "candidates": 0, "filled": 0}

    by_parent: dict[UUID, list[Chapter]] = {}
    for ch in chapters:
        if ch.parent_id is not None:
            by_parent.setdefault(ch.parent_id, []).append(ch)

    existing = {_norm_chapter_title(c.title) for c in chapters}

    rows = db.execute(
        select(DocumentBlock.page_number, DocumentBlock.content)
        .where(DocumentBlock.book_id == book_id, DocumentBlock.block_type == "heading")
        .order_by(DocumentBlock.order_index.asc())
    ).all()

    candidates: list[tuple[int, str]] = []
    for page, content in rows:
        title = str(content or "").strip()
        if not title or not page:
            continue
        if not _BODY_CHAPTER_RE.search(title):
            continue
        norm = _norm_chapter_title(title)
        if not norm or norm in existing:
            continue
        candidates.append((int(page), title[:1024]))

    # Containers = part/篇/编 wrappers (even when the outline gave them no
    # children at all — that is exactly the coarse-bookmark failure mode) plus
    # any node that already holds children.
    _CONTAINER_TITLE_RE = re.compile(
        r"第\s*[0-9一二三四五六七八九十百]+\s*[部分篇编]"
        r"|[上中下]\s*篇"
        r"|Part\s*[IVXLCivxlc\d]+",
        re.IGNORECASE,
    )
    containers = [
        c
        for c in chapters
        if c.parent_id is not None
        and (by_parent.get(c.id) or _CONTAINER_TITLE_RE.search(str(c.title or "")))
    ]
    if not containers:
        containers = [c for c in chapters if c.parent_id is not None and (c.level or 1) <= 1]
    containers.sort(key=lambda c: (int(c.page_start or 10**9), c.order_index or 0))

    def _container_for(page: int) -> Chapter | None:
        best: Chapter | None = None
        for c in containers:
            start = int(c.page_start or 0)
            end = int(c.page_end or 0) or 10**9
            if start <= page <= end:
                if best is None or start >= int(best.page_start or 0):
                    best = c
        return best

    added = 0
    next_order = max((c.order_index or 0) for c in chapters) + 1
    added_norms: set[str] = set()
    for page, title in candidates:
        parent = _container_for(page)
        if parent is None:
            continue
        norm = _norm_chapter_title(title)
        if norm in added_norms:
            continue
        siblings = by_parent.get(parent.id, [])
        if any(int(s.page_start or 0) == page for s in siblings):
            # Same page already has a chapter node — the outline won.
            continue
        ch = Chapter(
            book_id=book_id,
            parent_id=parent.id,
            title=title,
            level=(parent.level or 1) + 1,
            order_index=next_order,
            page_start=page,
            page_end=None,
        )
        next_order += 1
        added_norms.add(norm)
        db.add(ch)
        db.flush()
        siblings.append(ch)
        by_parent[parent.id] = siblings
        added += 1

    # Fill missing page_end: each chapter ends right before the next sibling, or
    # at its parent's end when it is the last child of a part. Runs even when no
    # chapter was added so previously-truncated ranges get repaired.
    filled = 0
    by_id = {c.id: c for c in chapters}
    for parent_id, kids in by_parent.items():
        ordered = sorted(
            [k for k in kids if k.page_start is not None],
            key=lambda c: int(c.page_start or 0),
        )
        parent_end = None
        parent = by_id.get(parent_id)
        if parent is not None and parent.page_end:
            parent_end = int(parent.page_end)
        for idx, kid in enumerate(ordered):
            if kid.page_end:
                continue
            end = (
                int(ordered[idx + 1].page_start or 0) - 1
                if idx + 1 < len(ordered)
                else parent_end
            )
            if end and end >= int(kid.page_start or 0):
                kid.page_end = end
                db.add(kid)
                filled += 1
    db.flush()

    if added or filled:
        reindex_book_chapters(db, book_id)
        if reassign:
            reassign_blocks_to_toc_tree(db, book_id)
        db.commit()

    return {"added": added, "candidates": len(candidates), "filled": filled}


def reindex_book_chapters(db: Session, book_id: UUID) -> int:
    """Renumber order_index in reading order (page_start first, then existing)."""
    chapters = list(
        db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all()
    )
    if not chapters:
        return 0
    by_parent: dict[UUID | None, list[Chapter]] = {}
    for ch in chapters:
        by_parent.setdefault(ch.parent_id, []).append(ch)
    root = next((c for c in chapters if c.level == 0 or c.parent_id is None), None)
    ordered: list[Chapter] = []
    seen: set[UUID] = set()

    def walk(node: Chapter) -> None:
        if node.id in seen:
            return
        seen.add(node.id)
        ordered.append(node)
        kids = sorted(
            by_parent.get(node.id, []),
            key=lambda c: (
                int(c.page_start) if c.page_start is not None else 10**9,
                c.order_index or 0,
            ),
        )
        for kid in kids:
            walk(kid)

    if root is not None:
        walk(root)
    for ch in chapters:
        if ch.id not in seen:
            walk(ch)

    for idx, ch in enumerate(ordered):
        if ch.order_index != idx:
            ch.order_index = idx
            db.add(ch)
    db.flush()
    return len(ordered)


def is_toc_guide_applied(book) -> bool:

    toc = (getattr(book, "knowledge_meta", None) or {}).get("toc_guide") or {}
    return isinstance(toc, dict) and toc.get("status") == "applied"


def chapter_page_covers(
    db: Session, book_id: UUID
) -> tuple[UUID | None, list[tuple[int, int, int, UUID]]]:
    """Return (root_id, [(level, start, end, chapter_id), ...]) for page→chapter hang."""
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc())
        ).all()
    )
    root_id: UUID | None = None
    covers: list[tuple[int, int, int, UUID]] = []
    for ch in chapters:
        if ch.level == 0 or ch.parent_id is None:
            root_id = ch.id
            continue
        if ch.page_start is None:
            continue
        start = int(ch.page_start)
        end = int(ch.page_end) if ch.page_end is not None else start
        if end < start:
            end = start
        covers.append((int(ch.level or 1), start, end, ch.id))
    return root_id, covers


def resolve_chapter_for_page(
    page: int | None,
    *,
    root_id: UUID,
    covers: list[tuple[int, int, int, UUID]],
) -> UUID:
    """Primary chapter for a PDF page (deepest level wins)."""
    primary, _all = resolve_chapters_for_page(page, root_id=root_id, covers=covers)
    return primary


def resolve_chapters_for_page(
    page: int | None,
    *,
    root_id: UUID,
    covers: list[tuple[int, int, int, UUID]],
) -> tuple[UUID, list[UUID]]:
    """Return (primary_chapter_id, all_matching_chapter_ids) for a PDF display page.

    Page numbers are PDF 1-based display pages (same as document_blocks.page_number
    and chapters.page_start/page_end). A page on a chapter boundary belongs to every
    cover that contains it — hanging follows the block/page, not print offsets.
    """
    if page is None:
        return root_id, [root_id]
    matched: list[tuple[int, UUID]] = []
    for level, start, end, cid in covers:
        if start <= int(page) <= end:
            matched.append((level, cid))
    if not matched:
        return root_id, [root_id]
    matched.sort(key=lambda x: x[0])  # ascending level
    ids = [cid for _, cid in matched]
    # deepest (max level) is primary
    primary = max(matched, key=lambda x: x[0])[1]
    # stable unique order: shallow → deep, primary last duplicate removed
    seen: set[UUID] = set()
    ordered: list[UUID] = []
    for cid in ids:
        if cid not in seen:
            seen.add(cid)
            ordered.append(cid)
    return primary, ordered


def reassign_blocks_to_toc_tree(
    db: Session,
    book_id: UUID,
    *,
    offset: int | None = None,
) -> int:
    """Hang blocks onto TOC by PDF display page; multi-membership on boundaries.

    ``page_number`` is the sole hang key. ``offset`` only fills optional
    ``print_page_number`` for UI; it is never used to choose chapters.
    """
    root_id, covers = chapter_page_covers(db, book_id)
    if root_id is None:
        return 0
    blocks = list(
        db.scalars(select(DocumentBlock).where(DocumentBlock.book_id == book_id)).all()
    )
    reassigned = 0
    for b in blocks:
        primary, all_ids = resolve_chapters_for_page(
            b.page_number, root_id=root_id, covers=covers
        )
        new_ids_str = [str(x) for x in all_ids]
        old_ids = list(b.chapter_ids or []) if isinstance(getattr(b, "chapter_ids", None), list) else []
        changed = b.chapter_id != primary or [str(x) for x in old_ids] != new_ids_str
        if changed:
            b.chapter_id = primary
            b.chapter_ids = new_ids_str
            reassigned += 1
        # print page is display-only metadata
        if b.page_number is not None and offset is not None:
            b.print_page_number = int(b.page_number) - int(offset)
        db.add(b)
    return reassigned


def apply_toc(db: Session, book_id: UUID) -> TocApplyResult:
    book = get_active_book(db, book_id)
    draft = get_toc_draft(book)
    if not draft.entries:
        raise TocGuideError("没有可应用的目录条目")

    # Ensure ranges exist
    if any(e.pdf_page_start is None for e in draft.entries):
        draft = calibrate_toc(db, book_id)

    entries = [e for e in draft.entries if e.pdf_page_start is not None]
    if not entries:
        raise TocGuideError("条目缺少 pdf_page_start，请先测算偏移或手工填写")

    max_page = int((draft.meta or {}).get("max_page") or 0)
    if max_page <= 0:
        max_page = max(int(e.pdf_page_end or e.pdf_page_start or 1) for e in entries)

    # Wipe old section summaries + chapters (keep document_blocks content).
    # chapter_id FK is ON DELETE SET NULL — without explicit delete, overviews
    # become orphans and disappear from the new tree.
    cleared = int(
        db.scalar(
            select(func.count()).select_from(SectionSummary).where(
                SectionSummary.book_id == book_id
            )
        )
        or 0
    )
    db.execute(delete(SectionSummary).where(SectionSummary.book_id == book_id))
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
    chapter_rows: list[tuple[Chapter, TocEntry]] = []
    order_index = 1
    for e in entries:
        level = int(e.level)
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else root
        ch = Chapter(
            book_id=book_id,
            parent_id=parent.id,
            title=(e.title or f"章节 {order_index}")[:1024],
            level=level,
            order_index=order_index,
            page_start=e.pdf_page_start,
            page_end=e.pdf_page_end,
        )
        db.add(ch)
        db.flush()
        stack.append((level, ch))
        chapter_rows.append((ch, e))
        order_index += 1

    reassigned = reassign_blocks_to_toc_tree(
        db, book_id, offset=draft.offset
    )

    # Coarse PDF bookmarks (part-only) must not erase chapter granularity:
    # promote 第N章 body headings under the part that contains them.
    try:
        expanded = expand_chapters_from_body_headings(db, book_id, reassign=False)
        if expanded.get("added"):
            reassigned += reassign_blocks_to_toc_tree(db, book_id, offset=draft.offset)
            logger.info(
                "expanded %s body chapters for book %s", expanded["added"], book_id
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("expand chapters from headings failed book=%s: %s", book_id, exc)

    draft.status = "applied"
    draft.meta = {
        **(draft.meta or {}),
        "applied_chapters": len(chapter_rows),
        "cleared_section_summaries": cleared,
        "need_section_summarize": True,
        "max_page": max_page,
    }
    save_toc_draft(db, book, draft)
    db.commit()

    return TocApplyResult(
        book_id=str(book_id),
        chapters=len(chapter_rows),
        reassigned_blocks=reassigned,
        offset=draft.offset,
        entries=len(entries),
        cleared_section_summaries=cleared,
    )


__all__ = [
    "TocGuideError",
    "analyze_toc",
    "apply_toc",
    "calibrate_toc",
    "chapter_page_covers",
    "get_toc_draft",
    "is_toc_guide_applied",
    "reassign_blocks_to_toc_tree",
    "resolve_chapter_for_page",
    "resolve_chapters_for_page",
    "update_toc_draft",
]
