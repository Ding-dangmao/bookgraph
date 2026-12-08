"""Chapter tree and block APIs."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.response import fail, ok
from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock

router = APIRouter(tags=["chapters"])


def _chapter_node(chapter: Chapter, children_map: dict[UUID | None, list[Chapter]]) -> dict:
    return {
        "id": str(chapter.id),
        "book_id": str(chapter.book_id),
        "parent_id": str(chapter.parent_id) if chapter.parent_id else None,
        "title": chapter.title,
        "level": chapter.level,
        "order_index": chapter.order_index,
        "page_start": chapter.page_start,
        "page_end": chapter.page_end,
        "children": [
            _chapter_node(child, children_map)
            for child in children_map.get(chapter.id, [])
        ],
    }


@router.get("/books/{book_id}/chapters")
def get_book_chapters(book_id: UUID, db: Session = Depends(get_db)):
    book = db.get(Book, book_id)
    if book is None or book.deleted_at is not None:
        return JSONResponse(status_code=404, content=fail("书籍不存在", code=404))

    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc(), Chapter.level.asc())
        ).all()
    )
    children_map: dict[UUID | None, list[Chapter]] = {}
    for ch in chapters:
        children_map.setdefault(ch.parent_id, []).append(ch)

    roots = children_map.get(None, [])
    tree = [_chapter_node(root, children_map) for root in roots]
    return ok({"book_id": str(book_id), "chapters": tree, "total": len(chapters)})


@router.get("/chapters/{chapter_id}/blocks")
def get_chapter_blocks(
    chapter_id: UUID,
    limit: int = Query(100, ge=1, le=500, description="每页条数"),
    offset: int = Query(0, ge=0, description="偏移量"),
    db: Session = Depends(get_db),
):
    chapter = db.get(Chapter, chapter_id)
    if chapter is None:
        return JSONResponse(status_code=404, content=fail("章节不存在", code=404))

    from backend.services.document import block_belongs_to_chapter, _parse_chapter_ids

    belong = block_belongs_to_chapter(chapter_id)
    total = int(
        db.scalar(select(func.count()).select_from(DocumentBlock).where(belong)) or 0
    )
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(belong)
            .order_by(
                DocumentBlock.page_number.asc().nullslast(),
                DocumentBlock.order_index.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return ok(
        {
            "chapter_id": str(chapter_id),
            "blocks": [
                {
                    "id": str(b.id),
                    "book_id": str(b.book_id),
                    "chapter_id": str(b.chapter_id) if b.chapter_id else None,
                    "chapter_ids": [str(x) for x in _parse_chapter_ids(getattr(b, "chapter_ids", None), b.chapter_id)],
                    "block_type": b.block_type,
                    "content": b.content,
                    "page_number": b.page_number,
                    "print_page_number": b.print_page_number,
                    "bbox": b.bbox,
                    "coord_system": b.coord_system,
                    "order_index": b.order_index,
                    "source_metadata": b.source_metadata or {},
                    "image_url": (
                        f"/api/books/{b.book_id}/images/{b.id}"
                        if (b.block_type or "").lower() == "image"
                        else None
                    ),
                }
                for b in blocks
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    )
