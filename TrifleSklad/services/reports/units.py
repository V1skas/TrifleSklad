import math
from typing import List, Optional, Tuple

import reflex as rx
from sqlalchemy.orm import joinedload
from sqlmodel import func, or_, select

from TrifleSklad.models import Owner, Product, ProductCatalog, Storage
from TrifleSklad.services.reports._helpers import apply_order_by


class UnitsReportService:
    """Сервіс звіту «Одиниці ТМЦ»."""

    def get_units_count(
        self,
        search: Optional[str] = None,
        catalog_id: Optional[int] = None,
        accounting: str = "all",
    ) -> int:
        statement = (
            select(func.count(Product.id))
            .join(ProductCatalog, Product.id_product_catalog == ProductCatalog.id)
            .where(Product.is_deleted == False)
        )
        if catalog_id is not None:
            statement = statement.where(Product.id_product_catalog == catalog_id)
        if accounting == "included":
            statement = statement.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            statement = statement.where(Product.excluded_from_accounting == True)
        if search is not None and search.strip():
            term = search.strip()
            like = f"%{term.lower()}%"
            conditions = [
                func.lower(ProductCatalog.title).like(like),
                func.lower(func.coalesce(Product.serial_number, "")).like(like),
            ]
            if term.isdigit():
                conditions.append(Product.id == int(term))
            statement = statement.where(or_(*conditions))

        with rx.session() as session:
            return session.exec(statement).one()

    def get_units_paginated(
        self,
        page: int = 1,
        limit: int = 20,
        count_items: int = 0,
        search: Optional[str] = None,
        catalog_id: Optional[int] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
        accounting: str = "all",
    ) -> Tuple[int, List[Product]]:
        total_pages = max(1, math.ceil(count_items / limit))
        skip = (max(1, page) - 1) * limit

        statement = (
            select(Product)
            .join(ProductCatalog, Product.id_product_catalog == ProductCatalog.id)
            .outerjoin(Storage, Product.id_storage == Storage.id)
            .outerjoin(Owner, Product.id_owner == Owner.id)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .where(Product.is_deleted == False)
        )
        if catalog_id is not None:
            statement = statement.where(Product.id_product_catalog == catalog_id)
        if accounting == "included":
            statement = statement.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            statement = statement.where(Product.excluded_from_accounting == True)
        if search is not None and search.strip():
            term = search.strip()
            like = f"%{term.lower()}%"
            conditions = [
                func.lower(ProductCatalog.title).like(like),
                func.lower(func.coalesce(Product.serial_number, "")).like(like),
            ]
            if term.isdigit():
                conditions.append(Product.id == int(term))
            statement = statement.where(or_(*conditions))

        sort_map = {
            "id": Product.id,
            "title": func.lower(ProductCatalog.title),
            "serial_number": func.lower(func.coalesce(Product.serial_number, "")),
            "count": Product.count,
            "storage": func.lower(func.coalesce(Storage.title, "")),
            "owner": func.lower(func.coalesce(Owner.title, "")),
            "excluded": Product.excluded_from_accounting,
        }
        statement = (
            apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=Product.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            )
            .offset(skip)
            .limit(limit)
        )

        with rx.session() as session:
            items = session.exec(statement).all()
            session.expunge_all()
            return total_pages, list(items)
