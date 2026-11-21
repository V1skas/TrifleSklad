"""TS-61 requests_products link table for concrete units in requests

Revision ID: c4d8e2f1a9b0
Revises: f2c8a4e1d6b3
Create Date: 2026-10-23 20:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4d8e2f1a9b0'
down_revision: Union[str, None] = 'f2c8a4e1d6b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'requests_products',
        sa.Column('id_request_product', sa.Integer(), nullable=False),
        sa.Column('id_product', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['id_product'], ['products.id']),
        sa.ForeignKeyConstraint(['id_request_product'], ['requests_products_catalog.id']),
        sa.PrimaryKeyConstraint('id_request_product', 'id_product'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('requests_products')
