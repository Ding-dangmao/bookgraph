"""Orchestrate section / entity / chapter summarization for a book."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.services.book_overview import summarize_book_overview
from backend.services.chapter_summarize import summarize_book_chapters
from backend.services.entity_text_summarize import summarize_book_entity_texts
from backend.services.section_summarize import summarize_book_sections


def summarize_book_full(
    db: Session,
    *,
    book_id: UUID,
    sections: bool = True,
    entities: bool = True,
    chapters: bool = True,
    force: bool = False,
    overview: bool = True,
) -> dict[str, Any]:
    """Run selected summarize stages. Does not commit."""
    out: dict[str, Any] = {}
    if sections:
        out["sections"] = summarize_book_sections(db, book_id=book_id, force=force)
    if entities:
        out["entities"] = summarize_book_entity_texts(db, book_id=book_id, force=force)
    if chapters:
        # Sections no longer write chapter text, so the chapter stage always owns
        # chapters.summary: force recomputes, otherwise only empty rows are filled.
        out["chapters"] = summarize_book_chapters(
            db, book_id=book_id, only_empty=not force, force=force
        )
    if overview:
        # After sections/chapters so overview samples fresh consecutive windows.
        out["overview"] = summarize_book_overview(db, book_id=book_id, force=force)
    return out
