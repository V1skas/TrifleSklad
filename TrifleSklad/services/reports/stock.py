from typing import List, Optional, Tuple

import reflex as rx
from sqlalchemy.orm import joinedload
from sqlmodel import func, or_, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.models import Product, ProductCatalog, Storage
from TrifleSklad.services.reports._helpers import apply_order_by


class StockReportService:
    """Сервіс звіту «Наявність ТМЦ»."""

    def get_stock_grouped(
        self,
        catalog_id: Optional[int] = None,
        storage_id: Optional[int] = None,
        owner_id: Optional[int] = None,
        exclude_types: Optional[List[int]] = None,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        sort_by: str = "title",
        sort_dir: str = "asc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
        accounting: str = "all",
    ) -> List[tuple]:
        exclude_types = exclude_types or []
        with rx.session() as session:
            statement = (
                select(
                    ProductCatalog.id,
                    ProductCatalog.title,
                    ProductCatalog.unit,
                    func.coalesce(func.sum(Product.count), 0),
                    func.count(Product.id),
                    ProductCatalog.divisible,
                    ProductCatalog.capacity,
                    ProductCatalog.no_fixed_capacity,
                    ProductCatalog.capacity_unit,
                )
                .join(Product, Product.id_product_catalog == ProductCatalog.id)
                .join(Storage, Storage.id == Product.id_storage)
                .where(Product.is_deleted == False)
                .where(Storage.is_deleted == False)
                .group_by(
                    ProductCatalog.id,
                    ProductCatalog.title,
                    ProductCatalog.unit,
                    ProductCatalog.divisible,
                    ProductCatalog.capacity,
                    ProductCatalog.no_fixed_capacity,
                    ProductCatalog.capacity_unit,
                )
            )
            if catalog_id is not None:
                statement = statement.where(ProductCatalog.id == catalog_id)
            if category_id is not None:
                statement = statement.where(
                    ProductCatalog.id_category.in_(
                        ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
                    )
                )
            if storage_id is not None:
                statement = statement.where(Product.id_storage == storage_id)
            if owner_id is not None:
                statement = statement.where(Product.id_owner == owner_id)
            if exclude_types:
                statement = statement.where(Storage.type.not_in(exclude_types))
            if accounting == "included":
                statement = statement.where(Product.excluded_from_accounting == False)
            elif accounting == "excluded":
                statement = statement.where(Product.excluded_from_accounting == True)
            if search:
                term = search.strip()
                if term:
                    like = f"%{term.lower()}%"
                    conditions = [
                        func.lower(ProductCatalog.title).like(like),
                        func.lower(func.coalesce(Product.serial_number, "")).like(like),
                    ]
                    if term.isdigit():
                        conditions.append(Product.id == int(term))
                    statement = statement.where(or_(*conditions))

            total_count_expr = func.coalesce(func.sum(Product.count), 0)
            units_count_expr = func.count(Product.id)
            sort_map = {
                "title": func.lower(ProductCatalog.title),
                "unit": func.lower(func.coalesce(ProductCatalog.unit, "")),
                "total_count": total_count_expr,
                "units_count": units_count_expr,
            }
            statement = apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=ProductCatalog.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="title",
                default_dir="asc",
            )

            rows = session.exec(statement).all()
            return [
                (
                    row[0],
                    row[1],
                    row[2],
                    row[3] or 0,
                    int(row[4] or 0),
                    bool(row[5]),
                    row[6] or 0,
                    bool(row[7]),
                    row[8],
                )
                for row in rows
            ]

    def get_stock_units(
        self,
        catalog_id: int,
        storage_id: Optional[int] = None,
        owner_id: Optional[int] = None,
        exclude_types: Optional[List[int]] = None,
        search: Optional[str] = None,
        accounting: str = "all",
    ) -> List[Product]:
        exclude_types = exclude_types or []
        statement = (
            select(Product)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .join(ProductCatalog, ProductCatalog.id == Product.id_product_catalog)
            .join(Storage, Storage.id == Product.id_storage)
            .where(Product.is_deleted == False)
            .where(Storage.is_deleted == False)
            .where(Product.id_product_catalog == catalog_id)
            .order_by(Product.id)
        )
        if storage_id is not None:
            statement = statement.where(Product.id_storage == storage_id)
        if owner_id is not None:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_types:
            statement = statement.where(Storage.type.not_in(exclude_types))
        if accounting == "included":
            statement = statement.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            statement = statement.where(Product.excluded_from_accounting == True)
        if search:
            term = search.strip()
            if term:
                like = f"%{term.lower()}%"
                conditions = [
                    func.lower(ProductCatalog.title).like(like),
                    func.lower(func.coalesce(Product.serial_number, "")).like(like),
                ]
                if term.isdigit():
                    conditions.append(Product.id == int(term))
                statement = statement.where(or_(*conditions))

        with rx.session() as session:
            products = session.exec(statement).all()
            if len(products) > 0:
                session.expunge_all()
            return list(products)
