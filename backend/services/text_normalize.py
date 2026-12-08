"""Text normalization for parsed PDF/OCR content.

Font subsets shipped without a ``ToUnicode`` map emit raw glyph indices into
the Unicode Private Use Area.  In 人卫版《病理学》 the subset encodes ``0``-``9``
as U+F356-U+F35F, so ``1971`` is stored as four PUA code points that every
model, regex and summary reads as garbage.  That makes the whole knowledge base
number-blind: years, percentages, dosages and section numbers all vanish.

This module repairs that mapping deterministically.  Nothing else is rewritten:
compatibility folding (NFKC) is offered separately so that ingest and backfill
stay byte-for-byte consistent, and so a fold can be rolled out deliberately
rather than as a side effect of fixing digits.

Unmapped PUA code points (e.g. the symbol subset in 清华版《数据结构》, which uses
U+F028-U+F0FB) are left untouched and reported by ``has_pua`` so parse quality
can flag the book instead of silently corrupting it.
"""

from __future__ import annotations

import re
import unicodedata

# 人卫版教材字体子集：U+F356 -> '0' ... U+F35F -> '9' (verified by decoding
# "1971"/"1989"/"35%"/"2019 年 3 月 21 日" against the book text).
_PUA_DIGITS: dict[int, str] = {0xF356 + i: str(i) for i in range(10)}

_PUA_RE = re.compile(r"[\ue000-\uf8ff]")


def repair_pua_digits(text: str) -> str:
    """Map PUA glyph code points back to ASCII digits; leave other PUA intact."""
    if not text or not _PUA_RE.search(text):
        return text
    return "".join(_PUA_DIGITS.get(ord(ch), ch) for ch in text)


def normalize_block_text(text: str) -> str:
    """Normalize text at the ingestion boundary.

    Deliberately limited to the PUA digit repair: it is lossless and the same
    operation is used to backfill existing rows, so old and new blocks agree.
    """
    if not text:
        return text
    return repair_pua_digits(text)


def fold_compat(text: str) -> str:
    """Fold Kangxi/CJK compatibility characters (⽤ -> 用). Opt-in, not ingest."""
    return unicodedata.normalize("NFKC", text or "")


def has_pua(text: str) -> bool:
    """True if any PUA code point survives repair (unmapped font subset)."""
    return bool(text) and _PUA_RE.search(text) is not None


def pua_ratio(text: str) -> float:
    """Fraction of characters still inside the PUA."""
    if not text:
        return 0.0
    hits = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    return hits / len(text)


# Above this ratio a block is almost certainly a broken font subset, not a
# stray symbol.  Used by parse-quality reporting.
PUA_SUSPECT_RATIO = 0.01
