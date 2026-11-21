"""TS-55 convert user VARCHAR(255) columns to TEXT

Revision ID: e7a9c3b1f2d4
Revises: c4d8e2f1a9b0
Create Date: 2026-11-21 18:40:00.000000

"""
from typing import Dict, List, Sequence, Tuple, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e7a9c3b1f2d4'
down_revision: Union[str, None] = 'c4d8e2f1a9b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table_name -> [(column_name, nullable), ...])
# Технічні / PK / FK / UNIQUE / INDEX / датові VARCHAR-колонки не чіпаємо
# (MySQL забороняє TEXT у ключах та індексах без довжини префікса).
_TEXT_COLUMNS: Dict[str, List[Tuple[str, bool]]] = {
    "roles": [("title", False), ("description", True)],
    "actions": [("title", False), ("description", True)],
    "workers": [
        ("fio", False),
        ("phone_number", True),
        ("email", True),
        ("position", True),
    ],
    "product_categories": [("title", False), ("description", True)],
    "products_catalog": [("title", False), ("description", True), ("unit", False)],
    "owners": [("title", False), ("description", True)],
    "suppliers": [
        ("title", False),
        ("description", True),
        ("address", False),
        ("email", False),
        ("contact_person", False),
        ("contact_phone", False),
        ("edrpou", False),
    ],
    "storages": [("title", False), ("description", True), ("address", False)],
    "products": [("serial_number", True)],
    "movements": [("comment", True)],
    "payment_types": [("description", True)],
    "nds_rates": [("description", True)],
    "admissions": [("invoice_number", True)],
    "client_issues": [("contract_number", False), ("installation_address", False)],
    "sales": [("client_info", True)],
    "requests": [("comment", True)],
}


def upgrade() -> None:
    """Upgrade schema."""
    for table_name, columns in _TEXT_COLUMNS.items():
        with op.batch_alter_table(table_name, schema=None) as batch_op:
            for col_name, nullable in columns:
                batch_op.alter_column(
                    col_name,
                    existing_type=sa.String(length=255),
                    type_=sa.Text(),
                    existing_nullable=nullable,
                )


def downgrade() -> None:
    """Downgrade schema."""
    for table_name, columns in _TEXT_COLUMNS.items():
        with op.batch_alter_table(table_name, schema=None) as batch_op:
            for col_name, nullable in columns:
                batch_op.alter_column(
                    col_name,
                    existing_type=sa.Text(),
                    type_=sa.String(length=255),
                    existing_nullable=nullable,
                )
