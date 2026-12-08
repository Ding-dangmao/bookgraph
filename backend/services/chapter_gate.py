"""Chapter-split human confirmation gate for all book downstream processing.

Books store confirmation in ``books.knowledge_meta``:
  - chapter_split_confirmed: bool (strict True)
  - chapter_split_confirmed_at: ISO timestamp

Until confirmed, parsing (MinerU / DocLayout image extract), knowledge extract,
summarize/restructure, embeddings, vision annotate, and ops fillers must not run.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.models.book import Book


class ChapterSplitUnconfirmedError(RuntimeError):
    """Raised when a book processing pipeline runs before human chapter confirm."""

    def __init__(self, message: str | None = None, *, book_id: UUID | str | None = None):
        super().__init__(
            message
            or "章节划分尚未人工确认，禁止继续处理。请先确认章节并点击同意。"
        )
        self.book_id = str(book_id) if book_id is not None else None
        self.reason = "chapter_split_unconfirmed"


def is_chapter_split_confirmed(book_or_meta: Book | dict[str, Any] | None) -> bool:
    """True only when knowledge_meta.chapter_split_confirmed is strictly True."""
    if book_or_meta is None:
        return False
    if isinstance(book_or_meta, dict):
        meta = book_or_meta
    else:
        meta = dict(getattr(book_or_meta, "knowledge_meta", None) or {})
    return meta.get("chapter_split_confirmed") is True


def require_chapter_split_confirmed(
    book: Book,
    *,
    action: str | None = None,
) -> None:
    if is_chapter_split_confirmed(book):
        return
    action_bit = f"，禁止{action}" if action else "，禁止继续处理"
    raise ChapterSplitUnconfirmedError(
        f"章节划分尚未人工确认{action_bit}。请先确认章节并点击同意。",
        book_id=getattr(book, "id", None),
    )


def require_book_chapter_confirmed(
    db: Session,
    book_id: UUID | str,
    *,
    action: str | None = None,
) -> Book:
    """Load active book and require chapter confirmation. Raises LookupError if missing."""
    bid = book_id if isinstance(book_id, UUID) else UUID(str(book_id))
    book = db.get(Book, bid)
    if book is None or getattr(book, "deleted_at", None) is not None:
        raise LookupError(f"book {bid} not found")
    require_chapter_split_confirmed(book, action=action)
    return book


def chapter_split_confirmed_sql(alias: str = "b") -> str:
    """SQL fragment: book alias has chapter_split_confirmed == true (json text)."""
    col = f"{alias}.knowledge_meta" if alias else "knowledge_meta"
    return f"(coalesce({col}->>'chapter_split_confirmed','') IN ('true','True'))"


__all__ = [
    "ChapterSplitUnconfirmedError",
    "is_chapter_split_confirmed",
    "require_chapter_split_confirmed",
    "require_book_chapter_confirmed",
    "chapter_split_confirmed_sql",
]
