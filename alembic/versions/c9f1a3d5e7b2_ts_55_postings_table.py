"""TS-55 add postings table for standalone receipts outside supplies

Revision ID: c9f1a3d5e7b2
Revises: b4e9d2c7a1f0
Create Date: 2026-12-05 01:45:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9f1a3d5e7b2"
down_revision: Union[str, None] = "b4e9d2c7a1f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "postings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("id_payment_type", sa.Integer(), nullable=True),
        sa.Column("id_supplier", sa.Integer(), nullable=True),
        sa.Column("flag_nds", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("id_nds_rate", sa.Integer(), nullable=True),
        sa.Column("dollar_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("invoice_number", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["id"], ["movements.id"]),
        sa.ForeignKeyConstraint(["id_nds_rate"], ["nds_rates.id"]),
        sa.ForeignKeyConstraint(["id_payment_type"], ["payment_types.id"]),
        sa.ForeignKeyConstraint(["id_supplier"], ["suppliers.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_postings_supplier", "postings", ["id_supplier"], unique=False)
    op.create_index("ix_postings_payment_type", "postings", ["id_payment_type"], unique=False)
    op.create_index("ix_postings_nds_rate", "postings", ["id_nds_rate"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_postings_nds_rate", table_name="postings")
    op.drop_index("ix_postings_payment_type", table_name="postings")
    op.drop_index("ix_postings_supplier", table_name="postings")
    op.drop_table("postings")