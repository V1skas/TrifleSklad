import math
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import case, exists, or_
from sqlalchemy.orm import joinedload
from sqlmodel import Session, func, select, update

from TrifleSklad.models import Owner, Product, ProductCatalog, Storage
from TrifleSklad.services._catalog_helpers import apply_sort_specs, like_ci, normalize_search


class OwnerDao:
    @staticmethod
    def get_all(session: Session, with_del: bool = False) -> Sequence[Owner]:
        statement = select(Owner)
        if not with_del:
            statement = statement.where(Owner.is_deleted == False)
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[Owner]:
        statement = select(Owner).where(Owner.id == id)
        if not with_del:
            statement = statement.where(Owner.is_deleted == False)
        return session.exec(statement).one_or_none()

    @staticmethod
    def get_default_id(session: Session) -> Optional[int]:
        statement = (
            select(Owner.id)
            .where(Owner.is_default == True)
            .where(Owner.is_deleted == False)
        )
        return session.exec(statement).first()

    @staticmethod
    def exists_by_title(title: str, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = select(Owner).where(Owner.title == title).where(Owner.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(Owner.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def clear_default(session: Session, exclude_id: Optional[int] = None) -> None:
        statement = update(Owner).where(Owner.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(Owner.id != exclude_id)
        session.exec(statement.values(is_default=False))

    @staticmethod
    def _build_filters(
        search_str: Optional[str] = None,
        chip_filter: str = "all",
    ) -> List:
        clauses: List = [Owner.is_deleted == False]
        term = normalize_search(search_str)
        if term:
            clauses.append(
                or_(
                    like_ci(Owner.title, term),
                    like_ci(Owner.description, term),
                )
            )
        if chip_filter == "default":
            clauses.append(Owner.is_default == True)
        elif chip_filter == "with_stock":
            clauses.append(
                exists(
                    select(Product.id)
                    .where(Product.id_owner == Owner.id)
                    .where(Product.is_deleted == False)
                )
            )
        elif chip_filter == "excluded":
            clauses.append(
                exists(
                    select(Product.id)
                    .where(Product.id_owner == Owner.id)
                    .where(Product.is_deleted == False)
                    .where(Product.excluded_from_accounting == True)
                )
            )
        return clauses

    @staticmethod
    def get_page(
        session: Session,
        *,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, Sequence[Owner]]:
        clauses = OwnerDao._build_filters(search_str=search_str, chip_filter=chip_filter)
        total_count = int(
            session.exec(select(func.count(Owner.id)).where(*clauses)).one() or 0
        )
        total_pages = max(math.ceil(total_count / limit), 1)
        safe_page = min(max(page, 1), total_pages)
        skip = (safe_page - 1) * limit

        statement = select(Owner).where(*clauses)
        col_map = {
            "id": Owner.id,
            "title": func.lower(Owner.title),
        }
        requested_cols = {c for c, _ in (sort_specs or [])}
        if "units_count" in requested_cols:
            col_map["units_count"] = (
                select(func.count(Product.id))
                .where(Product.id_owner == Owner.id)
                .where(Product.is_deleted == False)
                .scalar_subquery()
            )
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (Owner.is_default.desc(), func.lower(Owner.title).asc(), Owner.id.asc()),
        )
        items = session.exec(statement.offset(skip).limit(limit)).all()
        return total_count, total_pages, items

    @staticmethod
    def get_stats_for_owner_ids(
        session: Session, owner_ids: Sequence[int]
    ) -> Dict[int, Tuple[int, int, int, int]]:
        """owner_id -> (catalog_positions_count, units_count, storages_count, excluded_count)."""
        if not owner_ids:
            return {}
        rows = session.exec(
            select(
                Product.id_owner,
                func.count(func.distinct(Product.id_product_catalog)),
                func.count(Product.id),
                func.count(func.distinct(Product.id_storage)),
                func.sum(case((Product.excluded_from_accounting == True, 1), else_=0)),
            )
            .where(Product.id_owner.in_(list(owner_ids)))
            .where(Product.is_deleted == False)
            .group_by(Product.id_owner)
        ).all()
        return {
            int(oid): (
                int(pos_cnt or 0),
                int(u_cnt or 0),
                int(st_cnt or 0),
                int(excl_cnt or 0),
            )
            for oid, pos_cnt, u_cnt, st_cnt, excl_cnt in rows
        }

    @staticmethod
    def get_owner_storage_breakdown(
        session: Session,
        owner_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> List[Tuple]:
        if storage_types is not None and len(storage_types) == 0:
            return []

        units_expr = func.count(Product.id)
        excl_expr = func.sum(case((Product.excluded_from_accounting == True, 1), else_=0))

        statement = (
            select(
                Storage.id,
                Storage.title,
                Storage.type,
                units_expr,
                excl_expr,
            )
            .join(Storage, Storage.id == Product.id_storage)
            .where(Product.id_owner == owner_id)
            .where(Product.is_deleted == False)
        )
        if storage_types is not None:
            statement = statement.where(Storage.type.in_(list(storage_types)))

        statement = statement.group_by(Storage.id, Storage.title, Storage.type)
        col_map = {
            "storage_title": func.lower(Storage.title),
            "storage_type": Storage.type,
            "units_count": units_expr,
            "excluded_count": excl_expr,
        }
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(Storage.title).asc(), Storage.id.asc()),
        )
        return list(session.exec(statement).all())

    @staticmethod
    def get_owner_units(
        session: Session,
        owner_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        search: Optional[str] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Product], bool]:
        if storage_types is not None and len(storage_types) == 0:
            return [], False

        statement = (
            select(Product)
            .join(ProductCatalog, ProductCatalog.id == Product.id_product_catalog)
            .join(Storage, Storage.id == Product.id_storage)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .where(Product.id_owner == owner_id)
            .where(Product.is_deleted == False)
        )
        if storage_types is not None:
            statement = statement.where(Storage.type.in_(list(storage_types)))
        term = normalize_search(search)
        if term:
            statement = statement.where(
                or_(
                    like_ci(ProductCatalog.title, term),
                    like_ci(Product.serial_number, term),
                    like_ci(Storage.title, term),
                )
            )
        col_map = {
            "id": Product.id,
            "title": func.lower(ProductCatalog.title),
            "serial_number": func.lower(func.coalesce(Product.serial_number, "")),
            "count": Product.count,
            "storage": func.lower(Storage.title),
            "excluded": Product.excluded_from_accounting,
        }
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(ProductCatalog.title).asc(), Product.id.desc()),
        )
        rows = list(session.exec(statement.offset(offset).limit(limit + 1)).unique().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more

    @staticmethod
    def count_active_units(session: Session, owner_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Product.id))
                .where(Product.id_owner == owner_id)
                .where(Product.is_deleted == False)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: Owner, session: Session) -> Owner:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: Owner, session: Session) -> Owner:
        return session.merge(item)
