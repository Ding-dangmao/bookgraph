"""app_settings key-value store for runtime model routes

Revision ID: 20261205_0009
Revises: 20261129_0008
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261205_0009"
down_revision: Union[str, None] = "20261129_0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
          key TEXT PRIMARY KEY,
          value JSONB NOT NULL DEFAULT '{}'::jsonb,
          updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app_settings;")
