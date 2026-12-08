"""document_blocks.chapter_ids for multi-chapter hang (PDF page authority)

Revision ID: 20261129_0008
Revises: 20261117_0007
Create Date: 2026-11-29

page_number = PDF display page (1-based). chapter page_start/end use the same.
print_page_number remains optional display metadata only — never used for hanging.
chapter_ids lists all chapters a block belongs to (boundary pages may share a block).
chapter_id stays the primary (deepest) chapter for backward compatibility.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261129_0008"
down_revision: Union[str, None] = "20261117_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE document_blocks
          ADD COLUMN IF NOT EXISTS chapter_ids JSONB NOT NULL DEFAULT '[]'::jsonb;
        """
    )
    op.execute(
        """
        UPDATE document_blocks
           SET chapter_ids = jsonb_build_array(chapter_id::text)
         WHERE chapter_id IS NOT NULL
           AND (chapter_ids IS NULL OR chapter_ids = '[]'::jsonb);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_document_blocks_book_page
          ON document_blocks (book_id, page_number);
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_blocks_book_page;")
    op.execute("ALTER TABLE document_blocks DROP COLUMN IF EXISTS chapter_ids;")
