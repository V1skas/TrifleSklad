"""Catalog UI performance indexes

Revision ID: a8d4e1f2c9b3
Revises: f8a1c3e5b7d9
Create Date: 2026-12-02 09:45:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8d4e1f2c9b3"
down_revision: Union[str, None] = "f8a1c3e5b7d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index("ix_products_catalog_cat_alive", "products_catalog", ["id_category", "is_deleted"], unique=False)
    op.create_index("ix_storages_type_alive", "storages", ["type", "is_deleted"], unique=False)

    op.create_index("ix_products_catalog_alive", "products", ["id_product_catalog", "is_deleted"], unique=False)
    op.create_index("ix_products_storage_alive", "products", ["id_storage", "is_deleted"], unique=False)
    op.create_index("ix_products_owner_alive", "products", ["id_owner", "is_deleted"], unique=False)
    op.create_index(
        "ix_products_excluded_alive",
        "products",
        ["is_deleted", "excluded_from_accounting"],
        unique=False,
    )
    op.create_index(
        "ix_products_serial_prefix",
        "products",
        ["serial_number"],
        unique=False,
        mysql_length=64,
    )

    op.create_index("ix_movements_in_storage_id", "movements", ["id_incoming_storage", "id"], unique=False)
    op.create_index("ix_movements_dst_storage_id", "movements", ["id_destination_storage", "id"], unique=False)

    op.create_index(
        "ix_mpc_catalog_movement",
        "movements_products_catalog",
        ["id_product_catalog", "id_movement"],
        unique=False,
    )
    op.create_index("ix_mpc_movement", "movements_products_catalog", ["id_movement"], unique=False)

    op.create_index("ix_admissions_supplier", "admissions", ["id_supplier"], unique=False)
    op.create_index("ix_admissions_payment_type", "admissions", ["id_payment_type"], unique=False)
    op.create_index("ix_admissions_nds_rate", "admissions", ["id_nds_rate"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_admissions_nds_rate", table_name="admissions")
    op.drop_index("ix_admissions_payment_type", table_name="admissions")
    op.drop_index("ix_admissions_supplier", table_name="admissions")

    op.drop_index("ix_mpc_movement", table_name="movements_products_catalog")
    op.drop_index("ix_mpc_catalog_movement", table_name="movements_products_catalog")

    op.drop_index("ix_movements_dst_storage_id", table_name="movements")
    op.drop_index("ix_movements_in_storage_id", table_name="movements")

    op.drop_index("ix_products_serial_prefix", table_name="products")
    op.drop_index("ix_products_excluded_alive", table_name="products")
    op.drop_index("ix_products_owner_alive", table_name="products")
    op.drop_index("ix_products_storage_alive", table_name="products")
    op.drop_index("ix_products_catalog_alive", table_name="products")

    op.drop_index("ix_storages_type_alive", table_name="storages")
    op.drop_index("ix_products_catalog_cat_alive", table_name="products_catalog")
