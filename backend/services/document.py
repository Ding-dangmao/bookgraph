"""Build unified documents from persisted chapters and blocks."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from backend.models.book import Book
from backend.models.chapter import Chapter, DocumentBlock
from backend.models.summary import SectionSummary
from backend.schemas.document import (
    BlockListOut,
    UnifiedBlock,
    UnifiedChapter,
    UnifiedDocument,
    UnifiedSectionSummary,
)


class DocumentNotFoundError(LookupError):
    pass


def _parse_chapter_ids(raw: object, primary: UUID | None) -> list[UUID]:
    out: list[UUID] = []
    seen: set[UUID] = set()
    if isinstance(raw, list):
        for item in raw:
            try:
                cid = UUID(str(item))
            except (TypeError, ValueError):
                continue
            if cid not in seen:
                seen.add(cid)
                out.append(cid)
    if primary is not None and primary not in seen:
        out.append(primary)
    return out


def block_belongs_to_chapter(chapter_id: UUID):
    """Match primary chapter_id or multi-hang chapter_ids (PDF-page remount)."""
    return or_(
        DocumentBlock.chapter_id == chapter_id,
        DocumentBlock.chapter_ids.contains([str(chapter_id)]),
    )


def block_belongs_to_chapters(chapter_ids: list[UUID]):
    if not chapter_ids:
        return DocumentBlock.chapter_id.is_(None)  # never match empty
    parts = [DocumentBlock.chapter_id.in_(list(chapter_ids))]
    for cid in chapter_ids:
        parts.append(DocumentBlock.chapter_ids.contains([str(cid)]))
    return or_(*parts)


def ordered_blocks_by_page(blocks: list[DocumentBlock]) -> list[DocumentBlock]:
    """True reading order: by page, figures after that page's text.

    Blocks without a page number inherit the previous block's page so they stay
    where the old order already put them.
    """
    page_by_id: dict[UUID, int] = {}
    last_page = 0
    for b in blocks:
        if isinstance(b.page_number, int):
            last_page = b.page_number
        page_by_id[b.id] = last_page

    def sort_key(b: DocumentBlock) -> tuple[int, int, int]:
        is_image = 1 if (b.block_type or "").lower() == "image" else 0
        return (page_by_id.get(b.id, 0), is_image, b.order_index or 0)

    return sorted(blocks, key=sort_key)


def renumber_block_order(db: Session, book_id: UUID) -> dict[str, int]:
    """Rewrite ``order_index`` to 0..n-1 in true page reading order.

    DocLayout inserts figures with ``max(order_index)+1``, so every figure ends up
    after the last body block and drags section windows / evidence spans to the
    end of the book. Reordering by page with figures after the page's text fixes
    that. Idempotent: ties break on the existing order_index.
    """
    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    if not blocks:
        return {"blocks": 0, "changed": 0}

    ordered = ordered_blocks_by_page(blocks)
    changed = 0
    for idx, block in enumerate(ordered):
        if block.order_index != idx:
            block.order_index = idx
            changed += 1
    db.flush()
    return {"blocks": len(ordered), "changed": changed}


def _block_to_schema(block: DocumentBlock) -> UnifiedBlock:
    image_url = None
    if (block.block_type or "").lower() == "image":
        from backend.services.book_images import image_url_for_block

        image_url = image_url_for_block(block.book_id, block.id)
    chapter_ids = _parse_chapter_ids(getattr(block, "chapter_ids", None), block.chapter_id)
    return UnifiedBlock(
        id=block.id,
        block_type=block.block_type,
        content=block.content,
        page_number=block.page_number,
        print_page_number=block.print_page_number,
        bbox=block.bbox,
        coord_system=block.coord_system,
        order_index=block.order_index,
        source_metadata=block.source_metadata or {},
        chapter_id=block.chapter_id,
        chapter_ids=chapter_ids,
        image_url=image_url,
    )


def get_active_book(db: Session, book_id: UUID) -> Book:
    book = db.scalar(
        select(Book)
        .options(joinedload(Book.file))
        .where(Book.id == book_id, Book.deleted_at.is_(None))
    )
    if book is None:
        raise DocumentNotFoundError(f"book {book_id} not found")
    return book


def get_block(db: Session, book_id: UUID, block_id: UUID) -> UnifiedBlock:
    get_active_book(db, book_id)
    block = db.scalar(
        select(DocumentBlock).where(
            DocumentBlock.id == block_id,
            DocumentBlock.book_id == book_id,
        )
    )
    if block is None:
        raise DocumentNotFoundError(f"block {block_id} not found")
    return _block_to_schema(block)


def list_blocks(
    db: Session,
    book_id: UUID,
    *,
    chapter_id: UUID | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> BlockListOut:
    get_active_book(db, book_id)
    filters = [DocumentBlock.book_id == book_id]
    if chapter_id is not None:
        filters.append(block_belongs_to_chapter(chapter_id))

    total = int(
        db.scalar(select(func.count()).select_from(DocumentBlock).where(*filters)) or 0
    )

    stmt = (
        select(DocumentBlock)
        .where(*filters)
        .order_by(DocumentBlock.order_index.asc())
        .offset(max(offset, 0))
    )
    if limit is not None:
        stmt = stmt.limit(max(1, limit))

    blocks = list(db.scalars(stmt).all())
    return BlockListOut(
        book_id=book_id,
        chapter_id=chapter_id,
        blocks=[_block_to_schema(b) for b in blocks],
        total=total,
        limit=limit,
        offset=max(offset, 0),
    )


def build_unified_document(
    db: Session,
    book_id: UUID,
    *,
    include_blocks: bool = True,
) -> UnifiedDocument:
    book = get_active_book(db, book_id)
    chapters = list(
        db.scalars(
            select(Chapter)
            .where(Chapter.book_id == book_id)
            .order_by(Chapter.order_index.asc(), Chapter.level.asc())
        ).all()
    )

    blocks = list(
        db.scalars(
            select(DocumentBlock)
            .where(DocumentBlock.book_id == book_id)
            .order_by(DocumentBlock.order_index.asc())
        ).all()
    )
    total_blocks = len(blocks)
    block_counts: dict[UUID | None, int] = {}
    blocks_by_chapter: dict[UUID | None, list[UnifiedBlock]] = {}
    for block in blocks:
        hang_ids: list[UUID | None] = list(
            _parse_chapter_ids(getattr(block, "chapter_ids", None), block.chapter_id)
        )
        if not hang_ids:
            hang_ids = [None]
        schema = _block_to_schema(block) if include_blocks else None
        for cid in hang_ids:
            block_counts[cid] = block_counts.get(cid, 0) + 1
            if include_blocks and schema is not None:
                blocks_by_chapter.setdefault(cid, []).append(schema)

    section_by_chapter: dict[UUID | None, list[UnifiedSectionSummary]] = {}
    for sec in db.scalars(
        select(SectionSummary)
        .where(SectionSummary.book_id == book_id)
        .order_by(SectionSummary.order_index.asc())
    ).all():
        if not (sec.summary or "").strip():
            continue
        section_by_chapter.setdefault(sec.chapter_id, []).append(
            UnifiedSectionSummary(
                id=sec.id,
                heading_title=sec.heading_title,
                summary=sec.summary,
                order_index=sec.order_index or 0,
                page_start=sec.page_start,
                page_end=sec.page_end,
            )
        )

    node_map: dict[UUID, UnifiedChapter] = {}
    for ch in chapters:
        node_map[ch.id] = UnifiedChapter(
            id=ch.id,
            title=ch.title,
            level=ch.level,
            order_index=ch.order_index,
            page_start=ch.page_start,
            page_end=ch.page_end,
            parent_id=ch.parent_id,
            block_count=block_counts.get(ch.id, 0),
            summary=(ch.summary or None),
            section_summaries=section_by_chapter.get(ch.id, []),
            blocks=blocks_by_chapter.get(ch.id, []) if include_blocks else [],
            children=[],
        )

    roots: list[UnifiedChapter] = []
    for ch in chapters:
        node = node_map[ch.id]
        if ch.parent_id and ch.parent_id in node_map:
            node_map[ch.parent_id].children.append(node)
        else:
            roots.append(node)

    filename = book.file.filename if book.file else None
    content_type = book.file.content_type if book.file else None
    is_pdf = bool(
        (content_type and "pdf" in content_type.lower())
        or (filename and filename.lower().endswith(".pdf"))
    )

    return UnifiedDocument(
        book_id=book.id,
        title=book.title,
        parse_status=book.parse_status,
        graph_status=book.graph_status,
        file_content_type=content_type,
        file_filename=filename,
        is_pdf=is_pdf,
        chapters=roots,
        total_chapters=len(chapters),
        total_blocks=total_blocks,
        include_blocks=include_blocks,
        meta={
            "author": book.author,
            "category": book.category,
            "status": book.status,
        },
    )
