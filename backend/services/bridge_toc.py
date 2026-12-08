"""Book TOC with chapter→entity rollup for TOPC directory selection."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models.chapter import Chapter, DocumentBlock
from backend.models.graph import Entity, Evidence
from backend.schemas.bridge import BridgeTocChapter, BridgeTocOut
from backend.services.document import get_active_book

_CHAPTER_NUM_RE = re.compile(
    r"第\s*(\d+)\s*章|第\s*([一二三四五六七八九十百零〇两]+)\s*章|Chapter\s*(\d+)",
    re.IGNORECASE,
)
_PART_RE = re.compile(r"第\s*([0-9一二三四五六七八九十]+)\s*部分|Part\s*(\d+)", re.IGNORECASE)
_PAGE_IN_TITLE_RE = re.compile(r"[…\.]{1,}\s*(\d{1,4})\s*$")
_PAGE_TAIL_RE = re.compile(r"[\s·•\.．…—\-–—]*[0-9]{1,4}\s*$")
_ELLIPSIS_PAGE_RE = re.compile(r"[…\.]{2,}\s*[0-9]{1,4}\s*$")
# "8.1 异常" / "10.2.1 foo" — first integer is the parent chapter number
_SECTION_NUM_RE = re.compile(r"^(\d+)\.\d+")
# "01 FDE 的崛起" / "06 扩大收入" — zero-padded or plain chapter index + title
_NUMBERED_CHAPTER_RE = re.compile(r"^(\d{1,2})\s+(\S.+)$")
_HOMEWORK_MARK_RE = re.compile(r"^\d+\.\d+\s*◆")
_JUNK_EXACT = {"根目录", "目录", "全文", "代码说明", "版权声明", "内容提要", "索引", "CHAPTER"}
# Repeated callouts / slogans mistaken for headings (FDE-style books)
_JUNK_TITLE_SUBSTR = (
    "本章行动",
    "带走即用",
    "图书在版编目",
    "知识补给站",
    "参考文献说明",
)
_CN_NUM = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def _cn_to_int(text: str) -> int | None:
    t = (text or "").strip()
    if not t:
        return None
    if t.isdigit():
        return int(t)
    if t in _CN_NUM:
        return _CN_NUM[t]
    if t.startswith("十"):
        rest = t[1:]
        return 10 + (_CN_NUM.get(rest, 0) if rest else 0)
    if "十" in t:
        a, _, b = t.partition("十")
        return _CN_NUM.get(a, 0) * 10 + (_CN_NUM.get(b, 0) if b else 0)
    return None


def clean_chapter_title(title: str) -> str:
    t = unicodedata.normalize("NFKC", (title or "").strip())
    t = t.lstrip("+").strip()
    t = re.sub(r"^#+\s*", "", t)
    t = _ELLIPSIS_PAGE_RE.sub("", t)
    t = _PAGE_TAIL_RE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip(" /|")
    return t or (title or "").strip()


def extract_chapter_number(title: str) -> int | None:
    m = _CHAPTER_NUM_RE.search(title or "")
    if not m:
        return None
    for g in m.groups():
        if not g:
            continue
        if g.isdigit():
            return int(g)
        n = _cn_to_int(g)
        if n is not None:
            return n
    return None


def extract_numbered_chapter(title: str) -> tuple[int, str] | None:
    """Parse ``01 FDE 的崛起`` / ``6 扩大收入`` style chapter headings.

    Essay-style titles ``专题 · 01 …`` use numbers 101+ so they do not collide
    with the main module sequence.
    """
    t = clean_chapter_title(title)
    essay = re.match(r"^专题\s*[·•.\-—–]?\s*(\d{1,2})\s+(.+)$", t)
    if essay:
        num = int(essay.group(1))
        rest = essay.group(2).strip()
        if rest:
            return 100 + num, f"专题 · {num:02d} {rest}"
    m = _NUMBERED_CHAPTER_RE.match(t)
    if not m:
        return None
    num = int(m.group(1))
    if not 1 <= num <= 40:
        return None
    rest = m.group(2).strip()
    # reject section-like "8.1 …" (already handled elsewhere) and bare digits
    if rest.isdigit() or rest.upper() == "CHAPTER":
        return None
    if extract_section_chapter_number(t) is not None:
        return None
    if any(j in rest for j in _JUNK_TITLE_SUBSTR):
        return None
    # Chinese enumeration "一、…" is a section, not "1 标题"
    if re.match(r"^[一二三四五六七八九十]+[、.．]", rest):
        return None
    return num, f"{num:02d} {rest}" if num < 10 and m.group(1).startswith("0") else f"{num} {rest}"


def is_numbered_chapter_heading(title: str) -> bool:
    return extract_numbered_chapter(title) is not None


def extract_page_hint(title: str) -> int | None:
    m = _PAGE_IN_TITLE_RE.search(title or "")
    if m:
        return int(m.group(1))
    return None


def extract_section_chapter_number(title: str) -> int | None:
    """Return parent chapter number for section titles like '8.1 异常'."""
    t = clean_chapter_title(title)
    m = _SECTION_NUM_RE.match(t)
    return int(m.group(1)) if m else None


@dataclass
class _DisplayChapter:
    """A top-level chapter used for TOC roots."""

    chapter: Chapter
    number: int
    title: str
    body_page: int | None  # preferred page from body CHAPTER marker


def is_canonical_chapter(title: str) -> bool:
    t = clean_chapter_title(title)
    if not t or t in _JUNK_EXACT:
        return False
    if len(t) > 48:
        return False
    if any(j in t for j in _JUNK_TITLE_SUBSTR):
        return False
    if not _CHAPTER_NUM_RE.search(t):
        return False
    if any(x in t for x in ("习题", "运行过程", "本来就是", "《")):
        return False
    # bare "第1章" is a body marker, not preferred display title
    if re.fullmatch(r"第\s*\d+\s*章", t):
        return False
    return True


def is_displayable_section(title: str) -> bool:
    t = clean_chapter_title(title)
    if not t or t in _JUNK_EXACT:
        return False
    if len(t) > 48 or len(t) < 2:
        return False
    if "习题" in t or "家庭作业" in t or "尾注" in t:
        return False
    # CSAPP-style homework markers: "7.7 ◆"
    if _HOMEWORK_MARK_RE.match(t) or "◆" in t:
        return False
    if any(j in t for j in _JUNK_TITLE_SUBSTR):
        return False
    banned = (
        "CIP",
        "作者序",
        "版权",
        "内容提要",
        "运行结果",
        "提示",
        "索引",
        "Part ",
        "为初学者准备",
        "参考要点",
        "十道自测",
        "二十条反常识",
    )
    if any(b in t for b in banned):
        return False
    if t in {"+", "✿", "习题", "尾注", "练习"} or t.startswith("✿"):
        return False
    # Roman-numeral stubs (IX / IV) from OCR noise
    if re.fullmatch(r"[IVXLCDM]+", t, re.I) and len(t) <= 6:
        return False
    if t.isdigit() and len(t) <= 2:
        return False
    if _PART_RE.search(t) or re.fullmatch(r"第\s*\d+\s*章", t):
        return False
    # top-level numbered chapters are roots, not section children
    if is_numbered_chapter_heading(t):
        return False
    if t.startswith(("1.5", "2.", "3.", "4.", "5.")) and ("、" in t or ("函数" in t and len(t) > 24)):
        return False
    return True


_CONTAINER_RE = re.compile(
    r"第\s*[0-9一二三四五六七八九十百]+\s*部分"
    r"|Part\s*\d+"
    r"|[上中下]\s*篇"
    r"|第\s*[0-9一二三四五六七八九十百]+\s*篇"
    r"|第\s*[0-9一二三四五六七八九十百]+\s*编",
    re.IGNORECASE,
)
_JUNK_ROOT_EXACT = {
    "封面",
    "书名",
    "版权",
    "版权信息",
    "扉页",
    "前言",
    "序",
    "序言",
    "自序",
    "目录",
    "内容提要",
    "出版者的话",
    "出版说明",
    "作译者简介",
    "译者序",
    "译序",
    "关于作者",
    "关于术语的翻译",
    "作者",
    "推荐序",
    "简介",
    "参考文献",
    "索引",
    "附录",
    "结语",
    "后记",
    "译后记",
    "词汇表",
    "习题",
    "尾注",
    "练习",
    "复习题",
    "课后习题",
    "课后习题和问题",
    "人物专访",
    "套接字编程作业",
    "Contents",
    "Preface",
    "Foreword",
    "Index",
    "Appendix",
    "References",
    "CHAPTER",
    "Chapter",
}
_JUNK_ROOT_SUBSTR = (
    "习题解析",
    "课后习题",
    "复习题",
    "家庭作业",
    "Wireshark",
    "人物专访",
    "带走即用",
    "本章行动",
    "全部参考文献",
)


def _is_part_title(title: str) -> bool:
    return bool(_PART_RE.search(clean_chapter_title(title or "")))


def _is_container_title(title: str) -> bool:
    """Part / 篇 / 编 wrappers that hold real chapters underneath."""
    t = clean_chapter_title(title or "")
    if not t:
        return False
    return bool(_CONTAINER_RE.search(t))


def _is_chapter_heading(title: str) -> bool:
    """True for selectable chapter roots (第N章 … / numbered modules)."""
    t = clean_chapter_title(title or "")
    if not t or _is_synthetic_root_title(t):
        return False
    if "习题" in t or "尾注" in t or "家庭作业" in t:
        return False
    if is_canonical_chapter(t):
        return True
    # Long 第N章 titles rejected by is_canonical_chapter's length cap
    if extract_chapter_number(t) is not None and not re.fullmatch(r"第\s*\d+\s*章", t):
        return True
    # ``0 引言`` — extract_numbered_chapter rejects 0, but it is a real module root
    if re.match(r"^0\s+\S", t):
        return True
    if is_numbered_chapter_heading(t) or extract_numbered_chapter(t):
        return True
    return False


def _is_junk_toc_root(title: str) -> bool:
    """Front-matter / exercise stubs that should not be TOPC chapter roots."""
    t = clean_chapter_title(title or "")
    if not t or _is_synthetic_root_title(t):
        return True
    if t in _JUNK_ROOT_EXACT or t in _JUNK_EXACT:
        return True
    if any(j in t for j in _JUNK_ROOT_SUBSTR) or any(j in t for j in _JUNK_TITLE_SUBSTR):
        return True
    if t.startswith(("自序", "序言", "前言", "后记", "结语", "译后记", "参考文献", "附录")):
        return True
    if re.fullmatch(r"[IVXLCDM]+", t, re.I) and len(t) <= 6:
        return True
    # OCR book-filename / bare English cover lines
    if t.startswith("[") and ("清晰版" in t or "z-lib" in t.lower()):
        return True
    if re.fullmatch(r"Foreword by .+", t, re.I):
        return True
    return False


def _collect_display_chapters(chapters: list[Chapter]) -> list[_DisplayChapter]:
    """
    Build top-level chapters.

    Handles books (e.g. CSAPP) where MinerU splits headings into
    ``CHAPTER`` / ``8`` / ``异常控制流`` instead of ``第8章 异常控制流``.
    Prefers body markers for page_start; TOC ``第N章`` rows fill gaps.
    """
    by_num: dict[int, _DisplayChapter] = {}

    # 0) Numbered chapter headings in one cell: ``01 FDE 的崛起``.
    for ch in chapters:
        parsed = extract_numbered_chapter(ch.title or "")
        if parsed is None:
            continue
        num, display_title = parsed
        prev = by_num.get(num)
        body_page = ch.page_start
        if prev is None or (
            body_page is not None
            and (prev.body_page is None or body_page >= (prev.body_page or 0))
        ):
            by_num[num] = _DisplayChapter(
                chapter=ch,
                number=num,
                title=display_title,
                body_page=body_page,
            )

    # 1) Body markers: bare number followed by a real title (not a section).
    for i, ch in enumerate(chapters):
        raw = (ch.title or "").strip()
        if not (raw.isdigit() and 1 <= len(raw) <= 2):
            continue
        num = int(raw)
        nxt = chapters[i + 1] if i + 1 < len(chapters) else None
        if nxt is None:
            continue
        nxt_title = clean_chapter_title(nxt.title or "")
        if not nxt_title or nxt_title.isdigit() or nxt_title.upper() == "CHAPTER":
            continue
        if extract_section_chapter_number(nxt_title) is not None:
            continue
        if is_numbered_chapter_heading(nxt.title or ""):
            continue
        if is_canonical_chapter(nxt.title or ""):
            # already a full 第N章 title row — handled below
            continue
        display_title = f"第{num}章 {nxt_title}"
        prev = by_num.get(num)
        body_page = ch.page_start
        # Prefer explicit ``01 Title`` rows over split CHAPTER markers when both exist.
        if prev is not None and prev.body_page is not None and is_numbered_chapter_heading(
            prev.chapter.title or ""
        ):
            continue
        if prev is None or (
            body_page is not None
            and (prev.body_page is None or body_page >= (prev.body_page or 0))
        ):
            by_num[num] = _DisplayChapter(
                chapter=ch,
                number=num,
                title=display_title,
                body_page=body_page,
            )

    # 2) TOC / canonical 「第N章 …」 rows — fill missing numbers or improve titles.
    for ch in chapters:
        if not is_canonical_chapter(ch.title):
            continue
        num = extract_chapter_number(ch.title)
        if num is None:
            continue
        title = clean_chapter_title(ch.title)
        prev = by_num.get(num)
        if prev is None:
            by_num[num] = _DisplayChapter(
                chapter=ch,
                number=num,
                title=title,
                body_page=None,
            )
            continue
        # Keep body page marker id/page; upgrade title if TOC title is richer.
        if len(title) > len(prev.title):
            by_num[num] = _DisplayChapter(
                chapter=prev.chapter,
                number=num,
                title=title,
                body_page=prev.body_page,
            )

    # 3) Infer chapters that lost their CHAPTER/N marker (e.g. CSAPP ch.6)
    #    from the first ``N.x`` section page.
    first_section: dict[int, Chapter] = {}
    for ch in chapters:
        scn = extract_section_chapter_number(ch.title or "")
        if scn is None or scn in by_num or scn in first_section:
            continue
        t = clean_chapter_title(ch.title or "")
        # prefer top-level ``N.x`` (not ``N.x.y``) as chapter start anchor
        if not re.match(rf"^{scn}\.\d+(?!\.\d)\b", t):
            continue
        first_section[scn] = ch
    for num, ch in first_section.items():
        if num in by_num:
            continue
        by_num[num] = _DisplayChapter(
            chapter=ch,
            number=num,
            title=f"第{num}章",
            body_page=ch.page_start,
        )

    # 4) 「本章行动 · 第N章」callouts mark end of chapter N (essay-style books).
    #    Fill missing N / N+1 using nearby section rows as unique anchors.
    for i, ch in enumerate(chapters):
        t = clean_chapter_title(ch.title or "")
        if "本章行动" not in t:
            continue
        num = extract_chapter_number(t)
        if num is None or ch.page_start is None:
            continue

        prev_nums = [n for n in by_num if n < num]
        if num not in by_num and prev_nums:
            prev = by_num[max(prev_nums)]
            if prev.body_page is not None and ch.page_start > prev.body_page:
                guess = prev.body_page + max(1, (ch.page_start - prev.body_page) // 2)
                anchor = next(
                    (
                        cj
                        for cj in chapters
                        if cj.page_start is not None
                        and cj.page_start >= guess
                        and cj.page_start < ch.page_start
                        and is_displayable_section(cj.title or "")
                        and not is_numbered_chapter_heading(cj.title or "")
                    ),
                    None,
                )
                if anchor is not None:
                    by_num[num] = _DisplayChapter(
                        chapter=anchor,
                        number=num,
                        title=f"第{num}章",
                        body_page=anchor.page_start,
                    )

        nxt = num + 1
        if nxt not in by_num and any(n > nxt for n in by_num):
            anchor = None
            for j in range(i + 1, len(chapters)):
                if is_numbered_chapter_heading(chapters[j].title or ""):
                    break
                if (
                    is_displayable_section(chapters[j].title or "")
                    and chapters[j].page_start is not None
                ):
                    anchor = chapters[j]
                    break
            if anchor is not None:
                by_num[nxt] = _DisplayChapter(
                    chapter=anchor,
                    number=nxt,
                    title=f"第{nxt}章",
                    body_page=anchor.page_start,
                )

    if by_num:
        return [by_num[k] for k in sorted(by_num)]

    # 5) English / unnumbered TOC trees (e.g. Szeliski): use real level-2 chapters.
    fallback: list[_DisplayChapter] = []
    lvl2 = [
        c
        for c in chapters
        if (c.level or 0) == 2
        and clean_chapter_title(c.title or "")
        and clean_chapter_title(c.title or "") not in _JUNK_EXACT
    ]
    for idx, ch in enumerate(sorted(lvl2, key=lambda c: c.order_index or 0), start=1):
        title = clean_chapter_title(ch.title or "")
        fallback.append(
            _DisplayChapter(
                chapter=ch,
                number=idx,
                title=title,
                body_page=ch.page_start,
            )
        )
    return fallback


def _page_ranges_for_display(
    display: list[_DisplayChapter],
) -> dict[UUID, tuple[int, int]]:
    """Map display chapter id → [start_page, end_page) using body pages first."""
    items: list[tuple[_DisplayChapter, int | None]] = []
    for d in display:
        page = d.body_page
        if page is None:
            page = extract_page_hint(d.chapter.title)
        if page is None:
            page = d.chapter.page_start
        items.append((d, page))

    known = [(i, p) for i, (_, p) in enumerate(items) if p is not None]
    for i, (_, p) in enumerate(items):
        if p is not None:
            continue
        prev = next((pp for j, pp in reversed(known) if j < i), None)
        nxt = next((pp for j, pp in known if j > i), None)
        if prev is not None and nxt is not None and nxt > prev:
            items[i] = (items[i][0], prev + max(1, (nxt - prev) // 2))
        elif prev is not None:
            items[i] = (items[i][0], prev + 1)
        elif nxt is not None:
            items[i] = (items[i][0], max(1, nxt - 1))

    ranges: dict[UUID, tuple[int, int]] = {}
    for i, (d, start) in enumerate(items):
        if start is None:
            continue
        end = 10**9
        for j in range(i + 1, len(items)):
            if items[j][1] is not None and items[j][1] > start:
                end = items[j][1]
                break
        # Prefer explicit TOC page_end when present (English unnumbered trees).
        if d.chapter.page_end is not None:
            pe = int(d.chapter.page_end) + 1  # half-open
            if pe > start:
                end = min(end, pe) if end < 10**9 else pe
        ranges[d.chapter.id] = (start, end)
    return ranges


def _filter_children_for_chapter(
    chapter_num: int,
    candidates: list[Chapter],
) -> list[Chapter]:
    """Prefer sections whose number prefix matches the parent chapter."""
    matched = [
        c
        for c in candidates
        if extract_section_chapter_number(c.title or "") == chapter_num
    ]
    if matched:
        return matched
    # Fall back: drop sections that clearly belong to another chapter.
    return [
        c
        for c in candidates
        if (scn := extract_section_chapter_number(c.title or "")) is None
        or scn == chapter_num
    ]


def _collect_descendant_ids(
    chapter_id: UUID,
    children_map: dict[UUID | None, list[Chapter]],
) -> list[UUID]:
    out = [chapter_id]
    for child in children_map.get(chapter_id, []):
        out.extend(_collect_descendant_ids(child.id, children_map))
    return out


def _page_ranges_from_toc(display_chapters: list[Chapter]) -> dict[UUID, tuple[int, int]]:
    """Map display chapter id → [start_page, end_page) using TOC page hints."""
    items: list[tuple[Chapter, int | None]] = [
        (ch, extract_page_hint(ch.title)) for ch in display_chapters
    ]
    # fill missing page hints by interpolation / neighbor
    known = [(i, p) for i, (_, p) in enumerate(items) if p is not None]
    for i, (_, p) in enumerate(items):
        if p is not None:
            continue
        prev = next((pp for j, pp in reversed(known) if j < i), None)
        nxt = next((pp for j, pp in known if j > i), None)
        if prev is not None and nxt is not None and nxt > prev:
            items[i] = (items[i][0], prev + max(1, (nxt - prev) // 2))
        elif prev is not None:
            items[i] = (items[i][0], prev + 1)
        elif nxt is not None:
            items[i] = (items[i][0], max(1, nxt - 1))

    ranges: dict[UUID, tuple[int, int]] = {}
    for i, (ch, start) in enumerate(items):
        if start is None:
            continue
        end = 10**9
        for j in range(i + 1, len(items)):
            if items[j][1] is not None and items[j][1] > start:
                end = items[j][1]
                break
        ranges[ch.id] = (start, end)
    return ranges


def _entity_ids_for_page_range(
    chapters: list[Chapter],
    ents_by_ch: dict[UUID, set[UUID]],
    start_page: int,
    end_page: int,
) -> set[UUID]:
    rolled: set[UUID] = set()
    for c in chapters:
        ps = c.page_start
        if ps is None:
            continue
        if start_page <= ps < end_page:
            rolled |= ents_by_ch.get(c.id, set())
    return rolled


def expand_chapter_subtree_ids(
    db: Session,
    book_id: UUID,
    chapter_ids: list[UUID],
) -> list[UUID]:
    """Selected chapter ids + all descendant section nodes (stable order).

    TOPC often selects a display root (第N章); section summaries / figures /
    blocks hang on child chapter rows (1.1 / 1.2 …). Knowledge packs must
    expand the subtree so prompt grounding covers the whole selection.
    """
    if not chapter_ids:
        return []
    wanted = list(dict.fromkeys(chapter_ids))
    chapters = list(
        db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all()
    )
    children_map: dict[UUID | None, list[Chapter]] = defaultdict(list)
    for ch in chapters:
        children_map[ch.parent_id].append(ch)
    for kids in children_map.values():
        kids.sort(key=lambda c: (c.order_index or 0, c.level or 0, c.title or ""))

    out: list[UUID] = []
    seen: set[UUID] = set()
    for cid in wanted:
        for did in _collect_descendant_ids(cid, children_map):
            if did in seen:
                continue
            seen.add(did)
            out.append(did)
    return out


def resolve_entity_ids_for_chapters(
    db: Session,
    book_id: UUID,
    chapter_ids: list[UUID],
) -> list[UUID]:
    """Entity IDs for selected chapters via page-range rollup (TOC-aware)."""
    if not chapter_ids:
        return []

    chapters = list(
        db.scalars(select(Chapter).where(Chapter.book_id == book_id)).all()
    )
    by_id = {c.id: c for c in chapters}
    children_map: dict[UUID | None, list[Chapter]] = defaultdict(list)
    for ch in chapters:
        children_map[ch.parent_id].append(ch)

    display = [c for c in chapters if is_canonical_chapter(c.title)]
    display = sorted(display, key=lambda c: (extract_chapter_number(c.title) or 0, c.order_index or 0))
    page_ranges = _page_ranges_from_toc(display)

    ents_by_ch: dict[UUID, set[UUID]] = defaultdict(set)
    for chapter_id, entity_id in db.execute(
        select(Evidence.chapter_id, Evidence.entity_id).where(
            Evidence.book_id == book_id,
            Evidence.chapter_id.is_not(None),
            Evidence.entity_id.is_not(None),
        )
    ):
        if chapter_id and entity_id:
            ents_by_ch[chapter_id].add(entity_id)
    for chapter_id, entity_id in db.execute(
        select(DocumentBlock.chapter_id, Evidence.entity_id)
        .join(Evidence, Evidence.block_id == DocumentBlock.id)
        .where(
            DocumentBlock.book_id == book_id,
            DocumentBlock.chapter_id.is_not(None),
            Evidence.entity_id.is_not(None),
        )
    ):
        if chapter_id and entity_id:
            ents_by_ch[chapter_id].add(entity_id)

    entity_ids: set[UUID] = set()
    expanded_ids: set[UUID] = set()
    for cid in chapter_ids:
        ch = by_id.get(cid)
        if ch is None:
            continue
        if cid in page_ranges:
            start, end = page_ranges[cid]
            entity_ids |= _entity_ids_for_page_range(chapters, ents_by_ch, start, end)
            for c in chapters:
                ps = c.page_start
                if ps is not None and start <= ps < end:
                    expanded_ids.add(c.id)
        else:
            expanded_ids.update(_collect_descendant_ids(cid, children_map))
            entity_ids |= ents_by_ch.get(cid, set())
            for desc in _collect_descendant_ids(cid, children_map):
                entity_ids |= ents_by_ch.get(desc, set())

    if expanded_ids:
        block_ids = list(
            db.scalars(
                select(DocumentBlock.id).where(
                    DocumentBlock.book_id == book_id,
                    DocumentBlock.chapter_id.in_(expanded_ids),
                )
            ).all()
        )
        if block_ids:
            for row in db.execute(
                select(Evidence.entity_id).where(
                    Evidence.book_id == book_id,
                    Evidence.block_id.in_(block_ids),
                    Evidence.entity_id.is_not(None),
                )
            ):
                if row[0]:
                    entity_ids.add(row[0])

    return list(entity_ids)


def _is_synthetic_root_title(title: str) -> bool:
    t = clean_chapter_title(title)
    return t in _JUNK_EXACT or t in {"根目录", "全文"}


def _should_use_db_chapter_tree(book, chapters: list[Chapter]) -> bool:
    """Prefer persisted parent/child tree (matches Book reader) when it is usable.

    toc_guided books and heading trees with a synthetic root + real children
    should NOT go through CSAPP-style 「第N章」reconstruction.
    """
    if not chapters:
        return False
    meta = dict(getattr(book, "knowledge_meta", None) or {})
    split_mode = str(meta.get("chapter_split_mode") or "").strip().lower()
    toc = meta.get("toc_guide") if isinstance(meta.get("toc_guide"), dict) else {}
    if split_mode == "toc_guided" or (toc or {}).get("status") == "applied":
        return True

    by_parent: dict[UUID | None, list[Chapter]] = defaultdict(list)
    for ch in chapters:
        by_parent[ch.parent_id].append(ch)
    top = by_parent.get(None) or []
    if len(top) == 1 and _is_synthetic_root_title(top[0].title):
        kids = by_parent.get(top[0].id) or []
        return len(kids) >= 2
    # Multiple real roots already mirror the reader tree.
    real_tops = [c for c in top if not _is_synthetic_root_title(c.title)]
    return len(real_tops) >= 2 and any(by_parent.get(c.id) for c in real_tops)


def _build_toc_from_db_tree(
    chapters: list[Chapter],
    *,
    ents_by_ch: dict[UUID, set[UUID]],
    block_count_by_ch: dict[UUID, int],
    name_map: dict[UUID, str],
    sample_n: int,
) -> list[BridgeTocChapter]:
    """Emit TOPC roots from the same parent/child tree Book frontend uses."""
    by_parent: dict[UUID | None, list[Chapter]] = defaultdict(list)
    for ch in chapters:
        by_parent[ch.parent_id].append(ch)
    for kids in by_parent.values():
        kids.sort(key=lambda c: (c.order_index or 0, c.level or 0, c.title or ""))

    def _rollup_entities(ch_id: UUID) -> set[UUID]:
        rolled = set(ents_by_ch.get(ch_id, set()))
        for child in by_parent.get(ch_id, []):
            rolled |= _rollup_entities(child.id)
        return rolled

    def _rollup_blocks(ch_id: UUID) -> int:
        n = int(block_count_by_ch.get(ch_id, 0))
        for child in by_parent.get(ch_id, []):
            n += _rollup_blocks(child.id)
        return n

    def _samples(eids: set[UUID], n: int) -> list[dict[str, str]]:
        return sorted(
            [{"id": str(eid), "name": name_map.get(eid, str(eid))} for eid in eids],
            key=lambda x: x["name"],
        )[:n]

    raw_tops = by_parent.get(None) or []
    # Skip synthetic 根目录 — promote its children as selectable roots (like reader).
    display_roots: list[Chapter] = []
    for top in raw_tops:
        if _is_synthetic_root_title(top.title):
            display_roots.extend(by_parent.get(top.id) or [])
        else:
            display_roots.append(top)

    # 部分/篇/编 等容器：只要下面挂了真实章节，就提升章为根（含仅 1 个「第四部分」的情况）。
    promoted: list[Chapter] = []
    did_promote = False
    for root in display_roots:
        kids = by_parent.get(root.id) or []
        chapter_kids = [c for c in kids if _is_chapter_heading(c.title)]
        if _is_container_title(root.title) and chapter_kids:
            promoted.extend(chapter_kids)
            did_promote = True
        elif not _is_synthetic_root_title(root.title):
            promoted.append(root)
    if did_promote and promoted:
        display_roots = promoted

    # 丢掉封面/前言/习题等噪声根；空的「部分」容器也不要。
    cleaned: list[Chapter] = []
    for r in display_roots:
        if _is_junk_toc_root(r.title):
            continue
        kids = by_parent.get(r.id) or []
        if _is_container_title(r.title) and not any(
            _is_chapter_heading(c.title) or is_displayable_section(c.title) for c in kids
        ):
            continue
        cleaned.append(r)
    if cleaned:
        display_roots = cleaned

    # 有足够真章时只保留章级根（书名壳、序言壳不再占目录；0 引言等已算 chapter-like）。
    chapter_like = [r for r in display_roots if _is_chapter_heading(r.title)]
    if len(chapter_like) >= 3:
        display_roots = chapter_like

    # 同一「第N章」出现两次（正文卷 + 习题卷）：保留小节更多的那份。
    seen_num: dict[int, Chapter] = {}
    deduped: list[Chapter] = []
    for r in display_roots:
        num = extract_chapter_number(r.title or "")
        if num is None:
            deduped.append(r)
            continue
        prev = seen_num.get(num)
        if prev is None:
            seen_num[num] = r
            deduped.append(r)
            continue
        prev_secs = sum(
            1
            for c in (by_parent.get(prev.id) or [])
            if is_displayable_section(c.title) and not _is_chapter_heading(c.title)
        )
        cur_secs = sum(
            1
            for c in (by_parent.get(r.id) or [])
            if is_displayable_section(c.title) and not _is_chapter_heading(c.title)
        )
        if cur_secs > prev_secs:
            deduped = [r if x.id == prev.id else x for x in deduped]
            seen_num[num] = r
    display_roots = deduped

    roots: list[BridgeTocChapter] = []
    for ch in display_roots:
        title = clean_chapter_title(ch.title)
        if not title or _is_synthetic_root_title(title) or _is_junk_toc_root(title):
            continue
        # One level of sections under each root (TOPC accordion expects level≤1 roots).
        section_kids = [
            c
            for c in (by_parent.get(ch.id) or [])
            if is_displayable_section(c.title)
            and not _is_chapter_heading(c.title)
            and not _is_junk_toc_root(c.title)
        ]
        rolled = _rollup_entities(ch.id)
        children: list[BridgeTocChapter] = []
        for sec in section_kids[:40]:
            sec_ents = _rollup_entities(sec.id)
            children.append(
                BridgeTocChapter(
                    id=sec.id,
                    title=clean_chapter_title(sec.title),
                    level=2,
                    order_index=sec.order_index or 0,
                    page_start=sec.page_start,
                    page_end=sec.page_end,
                    parent_id=ch.id,
                    entity_count=len(sec_ents),
                    block_count=_rollup_blocks(sec.id),
                    summary=(sec.summary or None),
                    sample_entities=_samples(sec_ents, 3),
                    children=[],
                )
            )
        roots.append(
            BridgeTocChapter(
                id=ch.id,
                title=title,
                level=1,
                order_index=ch.order_index or 0,
                page_start=ch.page_start,
                page_end=ch.page_end,
                parent_id=None,
                entity_count=len(rolled),
                block_count=_rollup_blocks(ch.id),
                summary=(ch.summary or None),
                sample_entities=_samples(rolled, sample_n),
                children=children,
            )
        )
    return roots


def get_bridge_toc(db: Session, book_id: UUID, *, sample_n: int = 6) -> BridgeTocOut:
    book = get_active_book(db, book_id)
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc(), Chapter.level.asc())
        ).all()
    )

    ents_by_ch: dict[UUID, set[UUID]] = defaultdict(set)
    for chapter_id, entity_id in db.execute(
        select(Evidence.chapter_id, Evidence.entity_id).where(
            Evidence.book_id == book_id,
            Evidence.chapter_id.is_not(None),
            Evidence.entity_id.is_not(None),
        )
    ):
        if chapter_id and entity_id:
            ents_by_ch[chapter_id].add(entity_id)
    for chapter_id, entity_id in db.execute(
        select(DocumentBlock.chapter_id, Evidence.entity_id)
        .join(Evidence, Evidence.block_id == DocumentBlock.id)
        .where(
            DocumentBlock.book_id == book_id,
            DocumentBlock.chapter_id.is_not(None),
            Evidence.entity_id.is_not(None),
        )
    ):
        if chapter_id and entity_id:
            ents_by_ch[chapter_id].add(entity_id)

    # Count blocks per chapter in SQL: pulling ~12k rows into Python just to
    # tally them dominated this endpoint's latency.
    block_count_by_ch: dict[UUID, int] = {
        chapter_id: int(total)
        for chapter_id, total in db.execute(
            select(DocumentBlock.chapter_id, func.count())
            .where(
                DocumentBlock.book_id == book_id,
                DocumentBlock.chapter_id.is_not(None),
            )
            .group_by(DocumentBlock.chapter_id)
        )
        if chapter_id
    }

    all_entity_ids = {eid for ids in ents_by_ch.values() for eid in ids}
    name_map = {
        e.id: e.name
        for e in db.scalars(select(Entity).where(Entity.id.in_(all_entity_ids or []))).all()
    } if all_entity_ids else {}

    if _should_use_db_chapter_tree(book, chapters):
        roots = _build_toc_from_db_tree(
            chapters,
            ents_by_ch=ents_by_ch,
            block_count_by_ch=block_count_by_ch,
            name_map=name_map,
            sample_n=sample_n,
        )
        with_knowledge = sum(1 for n in roots if n.entity_count > 0)
        return BridgeTocOut(
            book_id=book.id,
            title=book.title,
            chapters=roots,
            total_chapters=len(chapters),
            chapters_with_knowledge=with_knowledge,
            stats={
                "entity_linked": len(all_entity_ids),
                "root_count": len(roots),
                "mode": "db_chapter_tree",
            },
        )

    display_sorted = _collect_display_chapters(chapters)
    page_ranges = _page_ranges_for_display(display_sorted)

    roots: list[BridgeTocChapter] = []
    for disp in display_sorted:
        ch = disp.chapter
        title = disp.title
        start_end = page_ranges.get(ch.id)
        if start_end:
            rolled = _entity_ids_for_page_range(chapters, ents_by_ch, start_end[0], start_end[1])
            block_count = sum(
                block_count_by_ch.get(c.id, 0)
                for c in chapters
                if c.page_start is not None and start_end[0] <= c.page_start < start_end[1]
            )
            # Prefer real tree children (markdown/hub rebuilds); else page-range sections.
            tree_children = [
                c
                for c in chapters
                if c.parent_id == ch.id
                and is_displayable_section(c.title)
                and not is_canonical_chapter(c.title)
                and not is_numbered_chapter_heading(c.title)
            ]
            if tree_children:
                child_candidates = tree_children
            else:
                child_candidates = [
                    c
                    for c in chapters
                    if c.page_start is not None
                    and start_end[0] <= c.page_start < start_end[1]
                    and is_displayable_section(c.title)
                    and not is_canonical_chapter(c.title)
                    and not is_numbered_chapter_heading(c.title)
                    and (ents_by_ch.get(c.id) or block_count_by_ch.get(c.id, 0) > 0)
                ]
                child_candidates = _filter_children_for_chapter(
                    disp.number, child_candidates
                )
        else:
            rolled = set(ents_by_ch.get(ch.id, set()))
            block_count = block_count_by_ch.get(ch.id, 0)
            child_candidates = []

        samples = sorted(
            [{"id": str(eid), "name": name_map.get(eid, str(eid))} for eid in rolled],
            key=lambda x: x["name"],
        )[:sample_n]

        children: list[BridgeTocChapter] = []
        for c in child_candidates[:8]:
            sec_ents = ents_by_ch.get(c.id, set())
            sec_samples = sorted(
                [{"id": str(eid), "name": name_map.get(eid, str(eid))} for eid in sec_ents],
                key=lambda x: x["name"],
            )[:3]
            children.append(
                BridgeTocChapter(
                    id=c.id,
                    title=clean_chapter_title(c.title),
                    level=2,
                    order_index=c.order_index or 0,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    parent_id=ch.id,
                    entity_count=len(sec_ents),
                    block_count=block_count_by_ch.get(c.id, 0),
                    summary=(c.summary or None),
                    sample_entities=sec_samples,
                    children=[],
                )
            )

        roots.append(
            BridgeTocChapter(
                id=ch.id,
                title=title,
                level=1,
                order_index=ch.order_index or 0,
                page_start=start_end[0] if start_end else ch.page_start,
                page_end=(start_end[1] - 1) if start_end and start_end[1] < 10**9 else ch.page_end,
                parent_id=None,
                entity_count=len(rolled),
                block_count=block_count,
                summary=(ch.summary or None),
                sample_entities=samples,
                children=children,
            )
        )

    if not roots:
        # fallback: cleaned short sections with knowledge
        for ch in chapters:
            if not is_displayable_section(ch.title):
                continue
            rolled = ents_by_ch.get(ch.id, set())
            if not rolled:
                continue
            samples = sorted(
                [{"id": str(eid), "name": name_map.get(eid, str(eid))} for eid in rolled],
                key=lambda x: x["name"],
            )[:sample_n]
            roots.append(
                BridgeTocChapter(
                    id=ch.id,
                    title=clean_chapter_title(ch.title),
                    level=ch.level or 1,
                    order_index=ch.order_index or 0,
                    page_start=ch.page_start,
                    page_end=ch.page_end,
                    parent_id=None,
                    entity_count=len(rolled),
                    block_count=block_count_by_ch.get(ch.id, 0),
                    summary=(ch.summary or None),
                    sample_entities=samples,
                    children=[],
                )
            )

    with_knowledge = sum(1 for n in roots if n.entity_count > 0)
    return BridgeTocOut(
        book_id=book.id,
        title=book.title,
        chapters=roots,
        total_chapters=len(chapters),
        chapters_with_knowledge=with_knowledge,
        stats={
            "entity_linked": len(all_entity_ids),
            "root_count": len(roots),
            "mode": "body_chapter_markers" if display_sorted else "sections",
        },
    )


__all__ = [
    "get_bridge_toc",
    "expand_chapter_subtree_ids",
    "resolve_entity_ids_for_chapters",
    "clean_chapter_title",
    "is_canonical_chapter",
]
