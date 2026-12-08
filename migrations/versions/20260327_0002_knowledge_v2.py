"""knowledge model v2: entities/relations fields + units + learning deps

Revision ID: 20260327_0002
Revises: 20260326_0001
Create Date: 2026-03-27 10:00:00

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260327_0002"
down_revision: Union[str, None] = "20260326_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("entities", sa.Column("domain", sa.String(length=128), nullable=True))
    op.add_column(
        "entities",
        sa.Column(
            "aliases",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "entities",
        sa.Column(
            "origin",
            sa.String(length=32),
            nullable=False,
            server_default="source_based",
        ),
    )
    op.add_column(
        "entities",
        sa.Column(
            "review_status",
            sa.String(length=32),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column(
        "entities",
        sa.Column(
            "schema_version",
            sa.String(length=32),
            nullable=False,
            server_default="v2",
        ),
    )
    op.create_index("ix_entities_origin", "entities", ["origin"])
    op.create_index("ix_entities_review_status", "entities", ["review_status"])

    op.add_column(
        "relations",
        sa.Column(
            "origin",
            sa.String(length=32),
            nullable=False,
            server_default="source_based",
        ),
    )
    op.add_column(
        "relations",
        sa.Column(
            "review_status",
            sa.String(length=32),
            nullable=False,
            server_default="pending",
        ),
    )
    op.create_index("ix_relations_origin", "relations", ["origin"])
    op.create_index("ix_relations_review_status", "relations", ["review_status"])

    op.create_table(
        "knowledge_units",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("unit_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.String(length=32), nullable=True),
        sa.Column("origin", sa.String(length=32), nullable=False, server_default="llm_supplemented"),
        sa.Column("review_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "extraction_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("graph_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_knowledge_units_entity_id", "knowledge_units", ["entity_id"])
    op.create_index("ix_knowledge_units_unit_type", "knowledge_units", ["unit_type"])
    op.create_index("ix_knowledge_units_origin", "knowledge_units", ["origin"])
    op.create_index("ix_knowledge_units_review_status", "knowledge_units", ["review_status"])
    op.create_index("ix_knowledge_units_extraction_run_id", "knowledge_units", ["extraction_run_id"])
    op.create_index(
        "ix_knowledge_units_entity_type",
        "knowledge_units",
        ["entity_id", "unit_type"],
    )

    op.create_table(
        "learning_dependencies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "source_entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dependency_type", sa.String(length=64), nullable=False),
        sa.Column("origin", sa.String(length=32), nullable=False, server_default="graph_inferred"),
        sa.Column("review_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "book_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "extraction_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("graph_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_learning_dependencies_source_entity_id",
        "learning_dependencies",
        ["source_entity_id"],
    )
    op.create_index(
        "ix_learning_dependencies_target_entity_id",
        "learning_dependencies",
        ["target_entity_id"],
    )
    op.create_index(
        "ix_learning_dependencies_dependency_type",
        "learning_dependencies",
        ["dependency_type"],
    )
    op.create_index("ix_learning_dependencies_origin", "learning_dependencies", ["origin"])
    op.create_index(
        "ix_learning_dependencies_review_status",
        "learning_dependencies",
        ["review_status"],
    )
    op.create_index("ix_learning_dependencies_book_id", "learning_dependencies", ["book_id"])
    op.create_index(
        "ix_learning_dependencies_extraction_run_id",
        "learning_dependencies",
        ["extraction_run_id"],
    )
    op.create_index(
        "ix_learning_deps_source_target",
        "learning_dependencies",
        ["source_entity_id", "target_entity_id", "dependency_type"],
    )


def downgrade() -> None:
    op.drop_index("ix_learning_deps_source_target", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_extraction_run_id", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_book_id", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_review_status", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_origin", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_dependency_type", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_target_entity_id", table_name="learning_dependencies")
    op.drop_index("ix_learning_dependencies_source_entity_id", table_name="learning_dependencies")
    op.drop_table("learning_dependencies")

    op.drop_index("ix_knowledge_units_entity_type", table_name="knowledge_units")
    op.drop_index("ix_knowledge_units_extraction_run_id", table_name="knowledge_units")
    op.drop_index("ix_knowledge_units_review_status", table_name="knowledge_units")
    op.drop_index("ix_knowledge_units_origin", table_name="knowledge_units")
    op.drop_index("ix_knowledge_units_unit_type", table_name="knowledge_units")
    op.drop_index("ix_knowledge_units_entity_id", table_name="knowledge_units")
    op.drop_table("knowledge_units")

    op.drop_index("ix_relations_review_status", table_name="relations")
    op.drop_index("ix_relations_origin", table_name="relations")
    op.drop_column("relations", "review_status")
    op.drop_column("relations", "origin")

    op.drop_index("ix_entities_review_status", table_name="entities")
    op.drop_index("ix_entities_origin", table_name="entities")
    op.drop_column("entities", "schema_version")
    op.drop_column("entities", "review_status")
    op.drop_column("entities", "origin")
    op.drop_column("entities", "aliases")
    op.drop_column("entities", "domain")
