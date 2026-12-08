"""Section + entity text summaries; block FTS; embedding source types

Revision ID: 20261117_0006
Revises: 20261117_0005
Create Date: 2026-11-17 18:45:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261117_0006"
down_revision: Union[str, None] = "20261117_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS section_summaries (
            id UUID PRIMARY KEY,
            book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            chapter_id UUID REFERENCES chapters(id) ON DELETE SET NULL,
            order_index INTEGER NOT NULL DEFAULT 0,
            page_start INTEGER,
            page_end INTEGER,
            heading_title VARCHAR(1024),
            block_id_start UUID REFERENCES document_blocks(id) ON DELETE SET NULL,
            block_id_end UUID REFERENCES document_blocks(id) ON DELETE SET NULL,
            source_text_hash VARCHAR(64) NOT NULL DEFAULT '',
            summary TEXT NOT NULL,
            summary_meta JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_section_summaries_book_id "
        "ON section_summaries (book_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_section_summaries_book_chapter "
        "ON section_summaries (book_id, chapter_id, order_index)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS entity_text_summaries (
            id UUID PRIMARY KEY,
            entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
            book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            summary TEXT NOT NULL,
            evidence_count INTEGER NOT NULL DEFAULT 0,
            block_count INTEGER NOT NULL DEFAULT 0,
            source_text_hash VARCHAR(64) NOT NULL DEFAULT '',
            summary_meta JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_entity_text_summaries_entity_book UNIQUE (entity_id, book_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_entity_text_summaries_book_id "
        "ON entity_text_summaries (book_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_entity_text_summaries_entity_id "
        "ON entity_text_summaries (entity_id)"
    )

    # Full-text on document_blocks
    op.execute(
        """
        ALTER TABLE document_blocks
          ADD COLUMN IF NOT EXISTS content_tsv tsvector
          GENERATED ALWAYS AS (
            to_tsvector('simple', coalesce(content, ''))
          ) STORED
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_document_blocks_content_tsv "
        "ON document_blocks USING GIN (content_tsv)"
    )

    # Accelerate entity name ILIKE
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_entities_name_trgm "
        "ON entities USING GIN (name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_entities_canonical_trgm "
        "ON entities USING GIN (canonical_name gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_entities_canonical_trgm")
    op.execute("DROP INDEX IF EXISTS ix_entities_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_document_blocks_content_tsv")
    op.execute("ALTER TABLE document_blocks DROP COLUMN IF EXISTS content_tsv")
    op.execute("DROP TABLE IF EXISTS entity_text_summaries")
    op.execute("DROP TABLE IF EXISTS section_summaries")
