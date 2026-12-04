"""TS-55 add movements(date, id) index for backdated movements ordering

Revision ID: b4e9d2c7a1f0
Revises: a8d4e1f2c9b3
Create Date: 2026-12-05 01:35:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e9d2c7a1f0"
down_revision: Union[str, None] = "a8d4e1f2c9b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index("ix_movements_date_id", "movements", ["date", "id"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_movements_date_id", table_name="movements")
