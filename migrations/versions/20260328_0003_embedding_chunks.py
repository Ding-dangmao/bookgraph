"""pgvector embedding_chunks + tsvector helpers

Revision ID: 20260328_0003
Revises: 20260327_0002
Create Date: 2026-03-28 12:00:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20260328_0003"
down_revision: Union[str, None] = "20260327_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS embedding_chunks (
            id UUID PRIMARY KEY,
            source_type VARCHAR(32) NOT NULL,
            source_id UUID NOT NULL,
            book_id UUID REFERENCES books(id) ON DELETE CASCADE,
            entity_id UUID REFERENCES entities(id) ON DELETE CASCADE,
            content TEXT NOT NULL,
            embedding vector(1024) NOT NULL,
            model VARCHAR(128) NOT NULL DEFAULT 'BAAI/bge-m3',
            content_tsv tsvector GENERATED ALWAYS AS (
                to_tsvector('simple', coalesce(content, ''))
            ) STORED,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_embedding_chunks_source UNIQUE (source_type, source_id)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_embedding_chunks_book_id ON embedding_chunks (book_id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_chunks_entity_id ON embedding_chunks (entity_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_chunks_source_type ON embedding_chunks (source_type)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_chunks_content_tsv "
        "ON embedding_chunks USING GIN (content_tsv)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_embedding_chunks_embedding_hnsw "
        "ON embedding_chunks USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS embedding_chunks")
