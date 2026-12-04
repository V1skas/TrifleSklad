"""TS-55 add legacy_migration_map idempotency table

Revision ID: d1e2f3a4b5c6
Revises: c9f1a3d5e7b2
Create Date: 2026-12-05 02:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, None] = "c9f1a3d5e7b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "legacy_migration_map",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("legacy_key", sa.String(length=191), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("entity_type", "legacy_key", name="uq_legacy_migration_map_entity_key"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("legacy_migration_map")