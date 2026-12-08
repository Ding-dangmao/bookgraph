"""Local app users bound to TOPC unified account + extension attrs

Revision ID: 20261116_0004
Revises: 20260328_0003
Create Date: 2026-11-16 22:30:00

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20261116_0004"
down_revision: Union[str, None] = "20260328_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app_users (
            id UUID PRIMARY KEY,
            username VARCHAR(64) NOT NULL,
            display_name VARCHAR(128) NOT NULL DEFAULT '',
            email VARCHAR(255),
            external_source VARCHAR(32) NOT NULL DEFAULT 'oj-user',
            external_source_id VARCHAR(64) NOT NULL,
            oj_role_id INTEGER,
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            -- BookGraph / TOPC learning local extensions (not from account API)
            bio TEXT,
            timezone VARCHAR(64) DEFAULT 'Asia/Shanghai',
            learning_style VARCHAR(64),
            preferred_pace VARCHAR(64),
            content_complexity VARCHAR(64),
            learning_goals TEXT,
            preferred_formats JSONB NOT NULL DEFAULT '[]'::jsonb,
            notification_prefs JSONB NOT NULL DEFAULT '{}'::jsonb,
            extra_attrs JSONB NOT NULL DEFAULT '{}'::jsonb,
            last_login_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_app_users_username UNIQUE (username),
            CONSTRAINT uq_app_users_external UNIQUE (external_source, external_source_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_app_users_username ON app_users (username)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_sessions (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
            token_hash VARCHAR(128) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_auth_sessions_token_hash UNIQUE (token_hash)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_auth_sessions_user_id ON auth_sessions (user_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS auth_sessions")
    op.execute("DROP TABLE IF EXISTS app_users")
