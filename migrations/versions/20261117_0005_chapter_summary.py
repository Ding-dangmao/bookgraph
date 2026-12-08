"""Chapter paragraph summaries for TOPC prompt grounding

Revision ID: 20261117_0005
Revises: 20261116_0004
Create Date: 2026-11-17 18:30:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261117_0005"
down_revision: Union[str, None] = "20261116_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE chapters
          ADD COLUMN IF NOT EXISTS summary TEXT,
          ADD COLUMN IF NOT EXISTS summary_meta JSONB NOT NULL DEFAULT '{}'::jsonb;
        """
    )
    op.execute(
        """
        COMMENT ON COLUMN chapters.summary IS
          'Paragraph-grounded chapter/section summary for TOPC prompt fallback';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE chapters
          DROP COLUMN IF EXISTS summary_meta,
          DROP COLUMN IF EXISTS summary;
        """
    )
