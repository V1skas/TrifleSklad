"""TS-67 add capacity_unit to products_catalog

Revision ID: e9b2d4a6f1c3
Revises: d1e2f3a4b5c6
Create Date: 2026-12-06 21:55:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9b2d4a6f1c3"
down_revision: Union[str, None] = "d1e2f3a4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("products_catalog", sa.Column("capacity_unit", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("products_catalog", "capacity_unit")
