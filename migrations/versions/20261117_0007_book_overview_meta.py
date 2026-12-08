"""Book overview summary + knowledge_meta for restructure progress

Revision ID: 20261117_0007
Revises: 20261117_0006
Create Date: 2026-11-17 19:20:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261117_0007"
down_revision: Union[str, None] = "20261117_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE books
          ADD COLUMN IF NOT EXISTS overview_summary TEXT,
          ADD COLUMN IF NOT EXISTS knowledge_meta JSONB NOT NULL DEFAULT '{}'::jsonb;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE books
          DROP COLUMN IF EXISTS knowledge_meta,
          DROP COLUMN IF EXISTS overview_summary;
        """
    )
