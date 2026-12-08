"""Book upload and management service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from backend.core.enums import BookStatus, GraphStatus, ParseStatus
from backend.core import minio_client
from backend.models.book import Book, FileObject
from backend.schemas.books import (
    BookListOut,
    BookOut,
    BookUpdate,
    DuplicateFileOut,
    ExistingBookBrief,
    FileSummary,
)
from backend.services.storage import (
    StoredUpload,
    StorageValidationError,
    cleanup_temp,
    ensure_object_uploaded,
    prepare_upload,
    rollback_object,
)


class BookNotFoundError(LookupError):
    pass


class DuplicateBookFileError(Exception):
    def __init__(self, payload: DuplicateFileOut):
        super().__init__("duplicate file")
        self.payload = payload


CHAPTER_SPLIT_MODES = frozenset({"heading", "toc_guided"})


@dataclass
class BookCreateInput:
    title: str
    author: str | None = None
    category: str | None = None
    description: str | None = None
    force_create: bool = False
    chapter_split_mode: str = "heading"


def _to_book_out(book: Book) -> BookOut:
    file_summary = None
    if book.file is not None:
        file_summary = FileSummary.model_validate(book.file)
    return BookOut(
        id=book.id,
        title=book.title,
        author=book.author,
        category=book.category,
        description=book.description,
        overview_summary=getattr(book, "overview_summary", None),
        knowledge_meta=dict(getattr(book, "knowledge_meta", None) or {}),
        file_id=book.file_id,
        cover_path=book.cover_path,
        status=book.status,
        parse_status=book.parse_status,
        graph_status=book.graph_status,
        created_at=book.created_at,
        updated_at=book.updated_at,
        deleted_at=book.deleted_at,
        file=file_summary,
    )


def _get_active_book(db: Session, book_id: UUID) -> Book:
    book = db.scalar(
        select(Book)
        .options(joinedload(Book.file))
        .where(Book.id == book_id, Book.deleted_at.is_(None))
    )
    if book is None:
        raise BookNotFoundError(f"book {book_id} not found")
    return book


def create_book_from_upload(
    db: Session,
    *,
    meta: BookCreateInput,
    filename: str,
    content_type: str | None,
    data: bytes,
) -> BookOut:
    if not meta.title or not meta.title.strip():
        raise StorageValidationError("书名不能为空")

    split_mode = (meta.chapter_split_mode or "").strip().lower()
    if split_mode not in CHAPTER_SPLIT_MODES:
        raise StorageValidationError("chapter_split_mode 必须是 heading 或 toc_guided")

    upload: StoredUpload | None = None
    try:
        upload = prepare_upload(filename=filename, content_type=content_type, data=data)
        existing_file = db.scalar(
            select(FileObject).where(FileObject.sha256 == upload.sha256)
        )

        if existing_file is not None and not meta.force_create:
            existing_books = db.scalars(
                select(Book)
                .where(
                    Book.file_id == existing_file.id,
                    Book.deleted_at.is_(None),
                )
                .order_by(Book.created_at.desc())
            ).all()
            raise DuplicateBookFileError(
                DuplicateFileOut(
                    file_id=existing_file.id,
                    sha256=existing_file.sha256,
                    filename=existing_file.filename,
                    existing_books=[
                        ExistingBookBrief(
                            id=b.id,
                            title=b.title,
                            author=b.author,
                            created_at=b.created_at,
                        )
                        for b in existing_books
                    ],
                )
            )

        ensure_object_uploaded(upload)

        if existing_file is None:
            file_obj = FileObject(
                filename=upload.filename,
                content_type=upload.content_type,
                sha256=upload.sha256,
                storage_path=upload.storage_path,
                size_bytes=upload.size_bytes,
                meta={"original_filename": filename},
            )
            db.add(file_obj)
            db.flush()
        else:
            file_obj = existing_file

        knowledge_meta: dict = {
            "chapter_split_mode": split_mode,
            # Gate for all downstream pipelines. Must be manually confirmed.
            "chapter_split_confirmed": False,
            # Gate after DocLayout/MinerU image extract, before Vision.
            "images_extract_confirmed": False,
        }
        if split_mode == "toc_guided":
            knowledge_meta["toc_guide"] = {"status": "pending_pages"}

        from backend.services.book_categories import infer_book_category

        title = meta.title.strip()
        category = (meta.category or "").strip() or None
        if not category:
            category = infer_book_category(title)

        book = Book(
            title=title,
            author=(meta.author or "").strip() or None,
            category=category,
            description=meta.description,
            file_id=file_obj.id,
            cover_path=None,
            status=BookStatus.READY.value,
            parse_status=ParseStatus.PENDING.value,
            graph_status=GraphStatus.PENDING.value,
            knowledge_meta=knowledge_meta,
        )
        db.add(book)
        db.commit()
        db.refresh(book)
        book = _get_active_book(db, book.id)
        return _to_book_out(book)
    except DuplicateBookFileError:
        raise
    except Exception:
        db.rollback()
        rollback_object(upload)
        raise
    finally:
        cleanup_temp(upload)


def list_books(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    q: str | None = None,
    category: str | None = None,
) -> BookListOut:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)

    stmt = (
        select(Book)
        .options(joinedload(Book.file))
        .where(Book.deleted_at.is_(None))
    )
    count_stmt = select(func.count()).select_from(Book).where(Book.deleted_at.is_(None))

    if q:
        like = f"%{q.strip()}%"
        filt = or_(Book.title.ilike(like), Book.author.ilike(like))
        stmt = stmt.where(filt)
        count_stmt = count_stmt.where(filt)
    if category:
        stmt = stmt.where(Book.category == category.strip())
        count_stmt = count_stmt.where(Book.category == category.strip())

    total = int(db.scalar(count_stmt) or 0)
    items = db.scalars(
        stmt.order_by(Book.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique().all()

    return BookListOut(
        items=[_to_book_out(b) for b in items],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_book(db: Session, book_id: UUID) -> BookOut:
    return _to_book_out(_get_active_book(db, book_id))


def update_book(db: Session, book_id: UUID, payload: BookUpdate) -> BookOut:
    book = _get_active_book(db, book_id)
    data = payload.model_dump(exclude_unset=True)
    if "title" in data and data["title"] is not None:
        title = data["title"].strip()
        if not title:
            raise StorageValidationError("书名不能为空")
        book.title = title
    if "author" in data:
        author = data["author"]
        book.author = author.strip() if isinstance(author, str) and author.strip() else None
    if "category" in data:
        category = data["category"]
        book.category = (
            category.strip() if isinstance(category, str) and category.strip() else None
        )
    if "description" in data:
        book.description = data["description"]
    db.add(book)
    db.commit()
    db.refresh(book)
    return _to_book_out(_get_active_book(db, book.id))


def list_books_needing_parse(db: Session) -> list[Book]:
    """Books that have a file and have never completed parse (or failed)."""
    return list(
        db.scalars(
            select(Book)
            .options(joinedload(Book.file))
            .where(
                Book.deleted_at.is_(None),
                Book.file_id.is_not(None),
                Book.parse_status.in_(
                    [ParseStatus.PENDING.value, ParseStatus.FAILED.value]
                ),
            )
            .order_by(Book.created_at.asc())
        )
        .unique()
        .all()
    )


def list_books_needing_extract(db: Session) -> list[Book]:
    """Parsed books that have never completed knowledge extraction (or failed)."""
    return list(
        db.scalars(
            select(Book)
            .options(joinedload(Book.file))
            .where(
                Book.deleted_at.is_(None),
                Book.parse_status == ParseStatus.PARSED.value,
                Book.graph_status.in_(
                    [
                        GraphStatus.PENDING.value,
                        GraphStatus.FAILED.value,
                    ]
                ),
            )
            .order_by(Book.created_at.asc())
        )
        .unique()
        .all()
    )


def delete_book(db: Session, book_id: UUID) -> None:
    book = _get_active_book(db, book_id)
    file_id = book.file_id
    storage_path = book.file.storage_path if book.file else None

    book.deleted_at = datetime.now(timezone.utc)
    book.status = BookStatus.DELETED.value
    db.add(book)
    db.commit()

    if file_id is None:
        return

    remaining = db.scalar(
        select(func.count())
        .select_from(Book)
        .where(Book.file_id == file_id, Book.deleted_at.is_(None))
    )
    if remaining and remaining > 0:
        return

    file_obj = db.get(FileObject, file_id)
    if file_obj is not None:
        path = file_obj.storage_path or storage_path
        db.delete(file_obj)
        db.commit()
        if path:
            try:
                minio_client.remove_object(path)
            except Exception:
                pass
