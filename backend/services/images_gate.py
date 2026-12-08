"""Human confirmation gate after DocLayout/MinerU image extract, before Vision.

Books store confirmation in ``books.knowledge_meta``:
  - images_extract_confirmed: bool (strict True)
  - images_extract_confirmed_at: ISO timestamp

DocLayout YOLO extract may run in parallel with text parse. Vision annotate
needs extracted images + chapter context, and must wait for this confirm.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.models.book import Book


class ImagesExtractUnconfirmedError(RuntimeError):
    """Raised when Vision runs before human image-extract confirm."""

    def __init__(self, message: str | None = None, *, book_id: UUID | str | None = None):
        super().__init__(
            message
            or "抽图结果尚未人工确认，禁止启动 Vision。请先确认配图后再继续。"
        )
        self.book_id = str(book_id) if book_id is not None else None
        self.reason = "images_extract_unconfirmed"


def is_images_extract_confirmed(book_or_meta: Book | dict[str, Any] | None) -> bool:
    if book_or_meta is None:
        return False
    if isinstance(book_or_meta, dict):
        meta = book_or_meta
    else:
        meta = dict(getattr(book_or_meta, "knowledge_meta", None) or {})
    return meta.get("images_extract_confirmed") is True


def require_images_extract_confirmed(
    book: Book,
    *,
    action: str | None = None,
) -> None:
    if is_images_extract_confirmed(book):
        return
    action_bit = f"，禁止{action}" if action else "，禁止启动 Vision"
    raise ImagesExtractUnconfirmedError(
        f"抽图结果尚未人工确认{action_bit}。请先确认配图后再继续。",
        book_id=getattr(book, "id", None),
    )


def require_book_images_confirmed(
    db: Session,
    book_id: UUID | str,
    *,
    action: str | None = None,
) -> Book:
    bid = book_id if isinstance(book_id, UUID) else UUID(str(book_id))
    book = db.get(Book, bid)
    if book is None or getattr(book, "deleted_at", None) is not None:
        raise LookupError(f"book {bid} not found")
    require_images_extract_confirmed(book, action=action)
    return book


def images_extract_confirmed_sql(alias: str = "b") -> str:
    col = f"{alias}.knowledge_meta" if alias else "knowledge_meta"
    return f"(coalesce({col}->>'images_extract_confirmed','') IN ('true','True'))"


def mark_images_extract_confirmed(db: Session, book: Book) -> dict[str, Any]:
    """Set images_extract_confirmed=True on the book."""
    meta = dict(book.knowledge_meta or {})
    now = datetime.now(timezone.utc).isoformat()
    meta["images_extract_confirmed"] = True
    meta["images_extract_confirmed_at"] = now
    # Clear awaiting marker if present.
    meta.pop("images_extract_awaiting_confirm", None)
    book.knowledge_meta = meta
    db.add(book)
    try:
        flag_modified(book, "knowledge_meta")
    except Exception:  # noqa: BLE001
        pass
    db.commit()
    db.refresh(book)
    return {
        "book_id": str(book.id),
        "images_extract_confirmed": True,
        "images_extract_confirmed_at": now,
    }


def mark_awaiting_images_confirm(db: Session, book_id: UUID) -> dict[str, Any] | None:
    """After parse/DocLayout: mark book as waiting for image confirm (no Vision yet)."""
    book = db.get(Book, book_id)
    if book is None or book.deleted_at is not None:
        return None
    if is_images_extract_confirmed(book):
        return {
            "skipped": True,
            "reason": "already_confirmed",
            "book_id": str(book_id),
        }
    meta = dict(book.knowledge_meta or {})
    meta["images_extract_awaiting_confirm"] = True
    meta["images_extract_awaiting_confirm_at"] = datetime.now(timezone.utc).isoformat()
    book.knowledge_meta = meta
    db.add(book)
    try:
        flag_modified(book, "knowledge_meta")
    except Exception:  # noqa: BLE001
        pass
    db.commit()
    return {
        "skipped": True,
        "reason": "awaiting_images_confirm",
        "book_id": str(book_id),
    }


__all__ = [
    "ImagesExtractUnconfirmedError",
    "is_images_extract_confirmed",
    "require_images_extract_confirmed",
    "require_book_images_confirmed",
    "images_extract_confirmed_sql",
    "mark_images_extract_confirmed",
    "mark_awaiting_images_confirm",
]
