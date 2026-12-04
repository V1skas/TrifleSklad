import math
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import case, exists, or_
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import Session, func, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.declared import RequestStatus
from TrifleSklad.models import (
    Movement,
    MovementProductsCatalog,
    Owner,
    Product,
    ProductCatalog,
    ProductCategory,
    Request,
    RequestProductsCatalog,
    Storage,
)
from TrifleSklad.services._catalog_helpers import apply_sort_specs, like_ci, normalize_search


class ProductCatalogDao:
    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[ProductCatalog]:
        statement = select(ProductCatalog).options(joinedload(ProductCatalog.category)).where(ProductCatalog.id == id)
        if not with_del:
            statement = statement.where(ProductCatalog.is_deleted == False)
        return session.exec(statement).unique().one_or_none()

    @staticmethod
    def exists_by_title_unit(title: str, unit: str, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = (
            select(ProductCatalog)
            .where(ProductCatalog.title == title)
            .where(ProductCatalog.unit == unit)
            .where(ProductCatalog.is_deleted == False)
        )
        if exclude_id is not None:
            statement = statement.where(ProductCatalog.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def get_list_units(session: Session) -> List[str]:
        statement = select(ProductCatalog.unit).where(ProductCatalog.is_deleted == False).distinct()
        units = session.exec(statement).all()
        return sorted({u.strip() for u in units if u})

    @staticmethod
    def _build_catalog_filters(
        session: Session,
        search_str: Optional[str] = None,
        category_id: Optional[str] = None,
        chip_filter: str = "all",
    ) -> List:
        clauses: List = [ProductCatalog.is_deleted == False]

        if category_id and category_id not in ("", "all"):
            ids = ProductCategoryDao.get_self_and_descendant_ids(int(category_id), session)
            clauses.append(ProductCatalog.id_category.in_(ids))

        term = normalize_search(search_str)
        if term:
            unit_or_storage_match = exists(
                select(Product.id)
                .join(Storage, Storage.id == Product.id_storage)
                .where(Product.id_product_catalog == ProductCatalog.id)
                .where(Product.is_deleted == False)
                .where(
                    or_(
                        like_ci(Product.serial_number, term),
                        like_ci(Storage.title, term),
                    )
                )
            )
            clauses.append(
                or_(
                    like_ci(ProductCatalog.title, term),
                    like_ci(ProductCatalog.description, term),
                    unit_or_storage_match,
                )
            )

        if chip_filter == "in_stock":
            clauses.append(
                exists(
                    select(Product.id)
                    .where(Product.id_product_catalog == ProductCatalog.id)
                    .where(Product.is_deleted == False)
                    .where(Product.count > 0)
                )
            )
        elif chip_filter == "zero":
            clauses.append(
                ~exists(
                    select(Product.id)
                    .where(Product.id_product_catalog == ProductCatalog.id)
                    .where(Product.is_deleted == False)
                    .where(Product.count > 0)
                )
            )
        elif chip_filter == "uniq":
            clauses.append(ProductCatalog.uniq == True)
        elif chip_filter == "divisible":
            clauses.append(ProductCatalog.divisible == True)
        elif chip_filter == "excluded":
            clauses.append(
                exists(
                    select(Product.id)
                    .where(Product.id_product_catalog == ProductCatalog.id)
                    .where(Product.is_deleted == False)
                    .where(Product.excluded_from_accounting == True)
                )
            )
        return clauses

    @staticmethod
    def get_count_with_search(
        session: Session,
        search_str: Optional[str] = None,
        category_id: Optional[str] = None,
        chip_filter: str = "all",
    ) -> int:
        clauses = ProductCatalogDao._build_catalog_filters(
            session,
            search_str=search_str,
            category_id=category_id,
            chip_filter=chip_filter,
        )
        statement = select(func.count(ProductCatalog.id)).where(*clauses)
        return int(session.exec(statement).one() or 0)

    @staticmethod
    def get_page(
        session: Session,
        page: int = 1,
        count_items: int = 0,
        limit: int = 20,
        search_str: Optional[str] = None,
        category_id: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> Tuple[int, Sequence[ProductCatalog]]:
        clauses = ProductCatalogDao._build_catalog_filters(
            session,
            search_str=search_str,
            category_id=category_id,
            chip_filter=chip_filter,
        )
        total_pages = max(math.ceil(count_items / limit), 1)
        safe_page = min(max(page, 1), total_pages)
        skip = (safe_page - 1) * limit

        statement = (
            select(ProductCatalog)
            .join(ProductCategory, ProductCategory.id == ProductCatalog.id_category, isouter=True)
            .options(selectinload(ProductCatalog.category))
            .where(*clauses)
        )

        col_map = {
            "id": ProductCatalog.id,
            "title": func.lower(ProductCatalog.title),
            "category": func.lower(func.coalesce(ProductCategory.title, "")),
            "unit": func.lower(ProductCatalog.unit),
        }
        requested_cols = {c for c, _ in (sort_specs or [])}
        if "total_stock" in requested_cols:
            col_map["total_stock"] = (
                select(func.coalesce(func.sum(Product.count), 0.0))
                .where(Product.id_product_catalog == ProductCatalog.id)
                .where(Product.is_deleted == False)
                .scalar_subquery()
            )
        if "storages_count" in requested_cols:
            col_map["storages_count"] = (
                select(func.count(func.distinct(Product.id_storage)))
                .where(Product.id_product_catalog == ProductCatalog.id)
                .where(Product.is_deleted == False)
                .scalar_subquery()
            )

        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(ProductCatalog.title).asc(), ProductCatalog.id.asc()),
        )
        statement = statement.offset(skip).limit(limit)

        items = session.exec(statement).all()
        return total_pages, items

    @staticmethod
    def get_stats_for_catalog_ids(
        session: Session, catalog_ids: Sequence[int]
    ) -> Dict[int, Tuple[float, int, int, int]]:
        """Агрегати залишку лише для id поточної сторінки:
        catalog_id -> (total_stock, units_count, storages_count, excluded_count)."""
        if not catalog_ids:
            return {}
        rows = session.exec(
            select(
                Product.id_product_catalog,
                func.coalesce(func.sum(Product.count), 0.0),
                func.count(Product.id),
                func.count(func.distinct(Product.id_storage)),
                func.sum(case((Product.excluded_from_accounting == True, 1), else_=0)),
            )
            .where(Product.id_product_catalog.in_(list(catalog_ids)))
            .where(Product.is_deleted == False)
            .group_by(Product.id_product_catalog)
        ).all()
        return {
            int(cid): (float(total or 0.0), int(units or 0), int(storages or 0), int(excl or 0))
            for cid, total, units, storages, excl in rows
        }

    @staticmethod
    def get_storage_breakdown(session: Session, catalog_id: int) -> List[Tuple]:
        return list(
            session.exec(
                select(
                    Storage.id,
                    Storage.title,
                    Storage.type,
                    Owner.id,
                    Owner.title,
                    func.coalesce(func.sum(Product.count), 0.0),
                    func.count(Product.id),
                    func.sum(case((Product.excluded_from_accounting == True, 1), else_=0)),
                )
                .join(Storage, Storage.id == Product.id_storage)
                .join(Owner, Owner.id == Product.id_owner)
                .where(Product.id_product_catalog == catalog_id)
                .where(Product.is_deleted == False)
                .group_by(Storage.id, Storage.title, Storage.type, Owner.id, Owner.title)
                .order_by(func.lower(Storage.title).asc(), func.lower(Owner.title).asc())
            ).all()
        )

    @staticmethod
    def get_units_for_catalog(
        session: Session,
        catalog_id: int,
        storage_id: Optional[int] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Product], bool]:
        statement = (
            select(Product)
            .join(Storage, Storage.id == Product.id_storage)
            .join(Owner, Owner.id == Product.id_owner)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .where(Product.id_product_catalog == catalog_id)
            .where(Product.is_deleted == False)
        )
        if storage_id is not None and storage_id > 0:
            statement = statement.where(Product.id_storage == storage_id)
        term = normalize_search(search)
        if term:
            statement = statement.where(
                or_(
                    like_ci(Product.serial_number, term),
                    like_ci(Storage.title, term),
                    like_ci(Owner.title, term),
                )
            )
        statement = statement.order_by(Product.id.desc()).offset(offset).limit(limit + 1)
        rows = list(session.exec(statement).unique().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more

    @staticmethod
    def get_storage_options_for_catalog(session: Session, catalog_id: int) -> List[Tuple[str, str]]:
        rows = session.exec(
            select(Storage.id, Storage.title)
            .join(Product, Product.id_storage == Storage.id)
            .where(Product.id_product_catalog == catalog_id)
            .where(Product.is_deleted == False)
            .distinct()
            .order_by(func.lower(Storage.title).asc())
        ).all()
        return [(title, str(sid)) for sid, title in rows]

    @staticmethod
    def get_units_page_by_branch(
        session: Session,
        category_id: Optional[str] = None,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, Sequence[Product]]:
        clauses: List = [
            Product.is_deleted == False,
            ProductCatalog.is_deleted == False,
        ]
        if category_id and category_id not in ("", "all"):
            ids = ProductCategoryDao.get_self_and_descendant_ids(int(category_id), session)
            clauses.append(ProductCatalog.id_category.in_(ids))

        term = normalize_search(search_str)
        if term:
            clauses.append(
                or_(
                    like_ci(Product.serial_number, term),
                    like_ci(ProductCatalog.title, term),
                    like_ci(Storage.title, term),
                    like_ci(Owner.title, term),
                )
            )

        if chip_filter == "in_stock":
            clauses.append(Product.count > 0)
        elif chip_filter == "zero":
            clauses.append(Product.count <= 0)
        elif chip_filter == "uniq":
            clauses.append(ProductCatalog.uniq == True)
        elif chip_filter == "divisible":
            clauses.append(ProductCatalog.divisible == True)
        elif chip_filter == "excluded":
            clauses.append(Product.excluded_from_accounting == True)

        count_stmt = (
            select(func.count(Product.id))
            .join(ProductCatalog, ProductCatalog.id == Product.id_product_catalog)
            .join(Storage, Storage.id == Product.id_storage)
            .join(Owner, Owner.id == Product.id_owner)
            .where(*clauses)
        )
        total_count = int(session.exec(count_stmt).one() or 0)
        total_pages = max(math.ceil(total_count / limit), 1)
        safe_page = min(max(page, 1), total_pages)
        skip = (safe_page - 1) * limit

        statement = (
            select(Product)
            .join(ProductCatalog, ProductCatalog.id == Product.id_product_catalog)
            .join(Storage, Storage.id == Product.id_storage)
            .join(Owner, Owner.id == Product.id_owner)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .where(*clauses)
        )
        col_map = {
            "id": Product.id,
            "title": func.lower(ProductCatalog.title),
            "serial_number": func.lower(func.coalesce(Product.serial_number, "")),
            "count": Product.count,
            "storage": func.lower(Storage.title),
            "owner": func.lower(Owner.title),
            "excluded": Product.excluded_from_accounting,
        }
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (Product.id.desc(),),
        )
        items = session.exec(statement.offset(skip).limit(limit)).unique().all()
        return total_count, total_pages, items

    @staticmethod
    def get_recent_movements(
        session: Session, catalog_id: int, limit: int = 20
    ) -> List[Tuple[Movement, int]]:
        rows = session.exec(
            select(Movement, MovementProductsCatalog.count)
            .join(MovementProductsCatalog, MovementProductsCatalog.id_movement == Movement.id)
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.destination_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_owner),
            )
            .where(MovementProductsCatalog.id_product_catalog == catalog_id)
            .order_by(Movement.date.desc(), Movement.id.desc())
            .limit(limit)
        ).unique().all()
        return [(m, int(cnt or 0)) for m, cnt in rows]

    @staticmethod
    def count_active_units(session: Session, catalog_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Product.id))
                .where(Product.id_product_catalog == catalog_id)
                .where(Product.is_deleted == False)
            ).one()
            or 0
        )

    @staticmethod
    def count_open_requests(session: Session, catalog_id: int) -> int:
        return int(
            session.exec(
                select(func.count(func.distinct(Request.id)))
                .join(RequestProductsCatalog, RequestProductsCatalog.id_request == Request.id)
                .where(RequestProductsCatalog.id_product_catalog == catalog_id)
                .where(Request.is_deleted == False)
                .where(Request.status == RequestStatus.NEW)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: ProductCatalog, session: Session) -> ProductCatalog:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: ProductCatalog, session: Session) -> ProductCatalog:
        return session.merge(item)
