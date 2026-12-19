from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy import String, cast, func, or_
from sqlmodel import Session, col, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.declared import MovementsStatus, MovementsType, measure_unit, storage_type_list
from TrifleSklad.models import (
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
    ProductCategory,
    Sale,
    Storage,
    Supplier,
    Worker,
)
from TrifleSklad.services._catalog_helpers import like_ci, normalize_search

DEFAULT_LOOKUP_LIMIT = 30
_SENTINELS = {"", "all", "none", "-1"}


class LookupOption(BaseModel):
    """Елемент випадаючого списку асинхронного комбобокса."""

    id: str
    label: str
    subtitle: str = ""


class LookupPage(BaseModel):
    """Порція результатів серверного пошуку для AsyncCombobox."""

    items: list[LookupOption]
    has_more: bool


def _parse_int_id(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _SENTINELS:
        return None
    try:
        parsed = int(text)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _parse_int_list(values: Any) -> List[int]:
    if not values:
        return []
    result: List[int] = []
    seen: set[int] = set()
    for raw in values:
        parsed = _parse_int_id(raw)
        if parsed is not None and parsed not in seen:
            seen.add(parsed)
            result.append(parsed)
    return result


class LookupService:
    """Єдиний сервіс серверного пошуку, сортування та порційної видачі для AsyncCombobox."""

    @staticmethod
    def search_page(
        session: Session,
        kind: str,
        *,
        query: str = "",
        offset: int = 0,
        limit: int = DEFAULT_LOOKUP_LIMIT,
        filters: Optional[Dict[str, Any]] = None,
    ) -> LookupPage:
        term = normalize_search(query)
        eff_filters = filters or {}
        eff_offset = max(0, int(offset))
        eff_limit = max(1, int(limit))

        if kind == "storage":
            return LookupService._search_storage(session, term, eff_offset, eff_limit, eff_filters)
        if kind == "supplier":
            return LookupService._search_supplier(session, term, eff_offset, eff_limit, eff_filters)
        if kind == "worker":
            return LookupService._search_worker(session, term, eff_offset, eff_limit, eff_filters)
        if kind == "product_catalog":
            return LookupService._search_product_catalog(
                session, term, eff_offset, eff_limit, eff_filters
            )
        if kind == "sale":
            return LookupService._search_sale(session, term, eff_offset, eff_limit, eff_filters)
        raise ValueError(f"Unsupported lookup kind: {kind!r}")

    @staticmethod
    def resolve_label(session: Session, kind: str, item_id: str | int) -> str:
        """Точковий запит назви за PK без фільтра is_deleted (для Edit/архівних записів)."""
        parsed_id = _parse_int_id(item_id)
        if parsed_id is None:
            return ""
        options = LookupService.resolve_labels(session, kind, [parsed_id])
        return options[0].label if options else ""

    @staticmethod
    def resolve_labels(
        session: Session,
        kind: str,
        item_ids: Sequence[str | int],
    ) -> List[LookupOption]:
        """Батч-резолв назв без фільтра is_deleted із збереженням порядку item_ids."""
        ids = _parse_int_list(item_ids)
        if not ids:
            return []

        by_id: Dict[int, LookupOption] = {}
        if kind == "storage":
            rows = session.exec(select(Storage).where(col(Storage.id).in_(ids))).all()
            for s in rows:
                by_id[int(s.id)] = LookupService._storage_to_option(s, mixed_types=True)
        elif kind == "supplier":
            rows = session.exec(select(Supplier).where(col(Supplier.id).in_(ids))).all()
            for sup in rows:
                by_id[int(sup.id)] = LookupService._supplier_to_option(sup)
        elif kind == "worker":
            rows = session.exec(select(Worker).where(col(Worker.id).in_(ids))).all()
            for w in rows:
                by_id[int(w.id)] = LookupService._worker_to_option(w)
        elif kind == "product_catalog":
            stmt = (
                sa.select(ProductCatalog, col(ProductCategory.title))
                .outerjoin(
                    ProductCategory,
                    col(ProductCategory.id) == col(ProductCatalog.id_category),
                )
                .where(col(ProductCatalog.id).in_(ids))
            )
            for cat, cat_title in session.execute(stmt).all():
                by_id[int(cat.id)] = LookupService._catalog_to_option(cat, cat_title)
        elif kind == "sale":
            stmt = (
                sa.select(Sale, Movement, col(Worker.fio))
                .join(Movement, col(Sale.id) == col(Movement.id))
                .outerjoin(Worker, col(Sale.id_responsible) == col(Worker.id))
                .where(col(Sale.id).in_(ids))
            )
            for sale, movement, worker_fio in session.execute(stmt).all():
                by_id[int(sale.id)] = LookupService._sale_to_option(sale, movement, worker_fio)
        else:
            raise ValueError(f"Unsupported lookup kind: {kind!r}")

        return [by_id[item_id] for item_id in ids if item_id in by_id]

    # ──────────────────────────────────────────────────────────────────────
    # Реалізації по kind
    # ──────────────────────────────────────────────────────────────────────

    @staticmethod
    def _storage_to_option(s: Storage, *, mixed_types: bool) -> LookupOption:
        type_label = storage_type_list.get(s.type, "") if mixed_types else ""
        addr = (s.address or "").strip()
        parts = [p for p in (type_label, addr) if p]
        return LookupOption(
            id=str(s.id),
            label=s.title or "",
            subtitle=" • ".join(parts),
        )

    @staticmethod
    def _search_storage(
        session: Session,
        term: str,
        offset: int,
        limit: int,
        filters: Dict[str, Any],
    ) -> LookupPage:
        raw_types = filters.get("type_in")
        type_in: Optional[List[int]] = None
        if raw_types is not None:
            type_in = [int(t) for t in raw_types]
            if not type_in:
                return LookupPage(items=[], has_more=False)

        mixed_types = type_in is None or len(type_in) > 1
        stmt = select(Storage).where(col(Storage.is_deleted) == False)
        if type_in is not None:
            stmt = stmt.where(col(Storage.type).in_(type_in))
        if term:
            stmt = stmt.where(
                or_(
                    like_ci(col(Storage.title), term),
                    like_ci(func.coalesce(col(Storage.address), ""), term),
                )
            )
        stmt = (
            stmt.order_by(func.lower(col(Storage.title)).asc(), col(Storage.id).asc())
            .offset(offset)
            .limit(limit + 1)
        )
        rows = list(session.exec(stmt).all())
        has_more = len(rows) > limit
        items = [LookupService._storage_to_option(s, mixed_types=mixed_types) for s in rows[:limit]]
        return LookupPage(items=items, has_more=has_more)

    @staticmethod
    def _supplier_to_option(sup: Supplier) -> LookupOption:
        edrpou = (sup.edrpou or "").strip()
        addr = (sup.address or "").strip()
        parts = [f"ЄДРПОУ {edrpou}" if edrpou else "", addr]
        subtitle = " • ".join(p for p in parts if p)
        return LookupOption(id=str(sup.id), label=sup.title or "", subtitle=subtitle)

    @staticmethod
    def _search_supplier(
        session: Session,
        term: str,
        offset: int,
        limit: int,
        filters: Dict[str, Any],
    ) -> LookupPage:
        stmt = select(Supplier).where(col(Supplier.is_deleted) == False)
        if term:
            stmt = stmt.where(like_ci(col(Supplier.title), term))
        stmt = (
            stmt.order_by(func.lower(col(Supplier.title)).asc(), col(Supplier.id).asc())
            .offset(offset)
            .limit(limit + 1)
        )
        rows = list(session.exec(stmt).all())
        has_more = len(rows) > limit
        items = [LookupService._supplier_to_option(sup) for sup in rows[:limit]]
        return LookupPage(items=items, has_more=has_more)

    @staticmethod
    def _worker_to_option(w: Worker) -> LookupOption:
        return LookupOption(
            id=str(w.id),
            label=w.fio or "",
            subtitle=(w.position or "").strip(),
        )

    @staticmethod
    def _search_worker(
        session: Session,
        term: str,
        offset: int,
        limit: int,
        filters: Dict[str, Any],
    ) -> LookupPage:
        stmt = select(Worker).where(col(Worker.is_deleted) == False)
        if term:
            stmt = stmt.where(like_ci(col(Worker.fio), term))
        stmt = (
            stmt.order_by(func.lower(col(Worker.fio)).asc(), col(Worker.id).asc())
            .offset(offset)
            .limit(limit + 1)
        )
        rows = list(session.exec(stmt).all())
        has_more = len(rows) > limit
        items = [LookupService._worker_to_option(w) for w in rows[:limit]]
        return LookupPage(items=items, has_more=has_more)

    @staticmethod
    def _catalog_to_option(cat: ProductCatalog, category_title: Optional[str]) -> LookupOption:
        m_unit = measure_unit(bool(cat.divisible), cat.unit, cat.capacity_unit)
        unit_text = m_unit or (cat.unit or "").strip()
        parts = [p for p in ((category_title or "").strip(), unit_text) if p]
        return LookupOption(
            id=str(cat.id),
            label=cat.title or "",
            subtitle=" • ".join(parts),
        )

    @staticmethod
    def _search_product_catalog(
        session: Session,
        term: str,
        offset: int,
        limit: int,
        filters: Dict[str, Any],
    ) -> LookupPage:
        stmt = (
            sa.select(ProductCatalog, col(ProductCategory.title))
            .outerjoin(
                ProductCategory,
                col(ProductCategory.id) == col(ProductCatalog.id_category),
            )
            .where(col(ProductCatalog.is_deleted) == False)
        )

        cat_id = _parse_int_id(filters.get("category_id"))
        if cat_id is not None:
            subtree_ids = ProductCategoryDao.get_self_and_descendant_ids(cat_id, session)
            stmt = stmt.where(col(ProductCatalog.id_category).in_(subtree_ids))

        exclude_ids = _parse_int_list(filters.get("exclude_ids"))
        if exclude_ids:
            stmt = stmt.where(col(ProductCatalog.id).notin_(exclude_ids))

        storage_id = _parse_int_id(filters.get("storage_id"))
        owner_id = _parse_int_id(filters.get("owner_id"))
        exclude_product_ids = _parse_int_list(filters.get("exclude_product_ids"))
        in_stock_only = bool(filters.get("in_stock_only"))
        if (
            in_stock_only
            or storage_id is not None
            or owner_id is not None
            or exclude_product_ids
        ):
            stock_stmt = (
                sa.select(sa.literal(1))
                .select_from(Product)
                .where(
                    col(Product.id_product_catalog) == col(ProductCatalog.id),
                    col(Product.is_deleted) == False,
                )
            )
            if storage_id is not None:
                stock_stmt = stock_stmt.where(col(Product.id_storage) == storage_id)
            if owner_id is not None:
                stock_stmt = stock_stmt.where(col(Product.id_owner) == owner_id)
            if exclude_product_ids:
                stock_stmt = stock_stmt.where(col(Product.id).notin_(exclude_product_ids))
            stmt = stmt.where(stock_stmt.exists())

        if term:
            stmt = stmt.where(like_ci(col(ProductCatalog.title), term))

        stmt = (
            stmt.order_by(func.lower(col(ProductCatalog.title)).asc(), col(ProductCatalog.id).asc())
            .offset(offset)
            .limit(limit + 1)
        )
        rows = list(session.execute(stmt).all())
        has_more = len(rows) > limit
        items = [
            LookupService._catalog_to_option(cat, cat_title) for cat, cat_title in rows[:limit]
        ]
        return LookupPage(items=items, has_more=has_more)

    @staticmethod
    def _sale_to_option(
        sale: Sale,
        movement: Movement,
        worker_fio: Optional[str],
    ) -> LookupOption:
        date_str = (movement.date or "").strip()
        label = f"№{sale.id} від {date_str}" if date_str else f"№{sale.id}"
        client = (sale.client_info or "").strip()
        resp = (worker_fio or "").strip()
        parts = [p for p in (date_str, client, resp) if p]
        return LookupOption(
            id=str(sale.id),
            label=label,
            subtitle=" • ".join(parts),
        )

    @staticmethod
    def _search_sale(
        session: Session,
        term: str,
        offset: int,
        limit: int,
        filters: Dict[str, Any],
    ) -> LookupPage:
        stmt = (
            sa.select(Sale, Movement, col(Worker.fio))
            .join(Movement, col(Sale.id) == col(Movement.id))
            .outerjoin(Worker, col(Sale.id_responsible) == col(Worker.id))
            .where(col(Movement.type) == MovementsType.SALE)
            .where(col(Movement.status) != MovementsStatus.CANCELED)
        )

        if filters.get("only_returnable"):
            returnable_sale_ids = (
                select(Movement.id)
                .join(
                    MovementProductsCatalog,
                    col(MovementProductsCatalog.id_movement) == col(Movement.id),
                )
                .join(
                    MovementProducts,
                    col(MovementProducts.id_movement_product) == col(MovementProductsCatalog.id),
                )
                .join(Product, col(Product.id) == col(MovementProducts.id_product))
                .where(col(Movement.type) == MovementsType.SALE)
                .where(col(Movement.status) != MovementsStatus.CANCELED)
                .where(col(Product.is_deleted) == True)
            )
            include_id = _parse_int_id(filters.get("include_id"))
            if include_id is not None:
                stmt = stmt.where(
                    or_(
                        col(Sale.id).in_(returnable_sale_ids),
                        col(Sale.id) == include_id,
                    )
                )
            else:
                stmt = stmt.where(col(Sale.id).in_(returnable_sale_ids))

        if term:
            id_term = term.lstrip("№#").strip()
            search_clauses = [
                like_ci(col(Movement.date), term),
                like_ci(func.coalesce(col(Sale.client_info), ""), term),
                like_ci(func.coalesce(col(Worker.fio), ""), term),
            ]
            if id_term:
                search_clauses.append(like_ci(cast(col(Sale.id), String), id_term))
            stmt = stmt.where(or_(*search_clauses))

        stmt = stmt.order_by(col(Sale.id).desc()).offset(offset).limit(limit + 1)
        rows = list(session.execute(stmt).all())
        has_more = len(rows) > limit
        items = [
            LookupService._sale_to_option(sale, movement, worker_fio)
            for sale, movement, worker_fio in rows[:limit]
        ]
        return LookupPage(items=items, has_more=has_more)
