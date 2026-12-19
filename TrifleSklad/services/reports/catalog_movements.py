import math
from typing import Dict, List, NamedTuple, Optional, Tuple

import reflex as rx
from sqlalchemy.orm import aliased, joinedload
from sqlmodel import Session, func, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.declared import MovementsStatus, MovementsType
from TrifleSklad.models import (
    Admission,
    ClientIssue,
    Issue,
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Posting,
    Product,
    ProductCatalog,
    ProductCategory,
    Sale,
    SaleReturn,
    Supplier,
    Worker,
)


class CatalogMovementLine(NamedTuple):
    """Рядок діалогу/експорту звіту «Рух по каталогу ТМЦ» — одна позиція руху."""

    movement: Movement
    units: int
    amount: float
    price: float
    line_cost: Optional[float]
    supplier_title: Optional[str]
    recipient: Optional[str]
    sender: Optional[str]
    catalog_title: Optional[str] = None
    catalog_divisible: bool = False


def _base_movement_conditions(
    date_from: str = "",
    date_to: str = "",
    incoming_storage: Optional[str] = None,
    destination_storage: Optional[str] = None,
    incoming_owner: Optional[str] = None,
    destination_owner: Optional[str] = None,
) -> list:
    conditions = []
    if date_from:
        conditions.append(Movement.date >= date_from)
    if date_to:
        conditions.append(Movement.date <= date_to)

    def _add(column, value):
        if value and value not in ("", "all"):
            try:
                conditions.append(column == int(value))
            except (TypeError, ValueError):
                pass

    _add(Movement.id_incoming_storage, incoming_storage)
    _add(Movement.id_destination_storage, destination_storage)
    _add(Movement.id_incoming_owner, incoming_owner)
    _add(Movement.id_destination_owner, destination_owner)
    return conditions


class CatalogMovementsReportService:
    """Сервіс звіту «Рух по каталогу ТМЦ»."""

    @staticmethod
    def _catalog_summary_conditions(
        session: Session,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> list:
        conditions = _base_movement_conditions(
            date_from,
            date_to,
            incoming_storage,
            destination_storage,
            incoming_owner,
            destination_owner,
        )
        if exclude_canceled:
            conditions.append(Movement.status != MovementsStatus.CANCELED)
        if movement_types:
            conditions.append(Movement.type.in_(movement_types))
        if category_id is not None:
            conditions.append(
                ProductCatalog.id_category.in_(
                    ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
                )
            )
        if search:
            term = search.strip()
            if term:
                conditions.append(func.lower(ProductCatalog.title).like(f"%{term.lower()}%"))
        if accounting == "included":
            conditions.append(
                select(MovementProducts.id_product)
                .join(Product, Product.id == MovementProducts.id_product)
                .where(
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                    Product.excluded_from_accounting == False,
                )
                .exists()
            )
        elif accounting == "excluded":
            conditions.append(
                select(MovementProducts.id_product)
                .join(Product, Product.id == MovementProducts.id_product)
                .where(
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                    Product.excluded_from_accounting == True,
                )
                .exists()
            )
        return conditions

    @staticmethod
    def _movements_by_catalog_conditions(
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> list:
        conditions = _base_movement_conditions(
            date_from,
            date_to,
            incoming_storage,
            destination_storage,
            incoming_owner,
            destination_owner,
        )
        if exclude_canceled:
            conditions.append(Movement.status != MovementsStatus.CANCELED)
        if movement_types:
            conditions.append(Movement.type.in_(movement_types))
        if accounting == "included":
            conditions.append(
                select(MovementProducts.id_product)
                .join(Product, Product.id == MovementProducts.id_product)
                .where(
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                    Product.excluded_from_accounting == False,
                )
                .exists()
            )
        elif accounting == "excluded":
            conditions.append(
                select(MovementProducts.id_product)
                .join(Product, Product.id == MovementProducts.id_product)
                .where(
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                    Product.excluded_from_accounting == True,
                )
                .exists()
            )
        return conditions

    @staticmethod
    def _unit_amounts_at_movements(
        session: Session,
        catalog_ids: List[int],
        pairs: List[Tuple[int, int]],
    ) -> Dict[Tuple[int, int], float]:
        if not pairs or not catalog_ids:
            return {}

        units = session.exec(
            select(Product.id, Product.id_parent, Product.count).where(
                Product.id_product_catalog.in_(catalog_ids)
            )
        ).all()
        count_by_id: Dict[int, float] = {}
        children: Dict[int, List[int]] = {}
        for unit_id, parent_id, count in units:
            count_by_id[unit_id] = float(count or 0)
            if parent_id is not None:
                children.setdefault(parent_id, []).append(unit_id)

        first_rows = session.exec(
            select(MovementProducts.id_product, func.min(MovementProductsCatalog.id_movement))
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .where(MovementProductsCatalog.id_product_catalog.in_(catalog_ids))
            .group_by(MovementProducts.id_product)
        ).all()
        first_movement = {product_id: movement_id for product_id, movement_id in first_rows}

        subtree_cache: Dict[int, float] = {}

        def subtree(root: int) -> float:
            if root in subtree_cache:
                return subtree_cache[root]
            total = 0.0
            stack = [root]
            seen: set[int] = set()
            while stack:
                current = stack.pop()
                if current in seen:
                    continue
                seen.add(current)
                total += count_by_id.get(current, 0.0)
                stack.extend(children.get(current, ()))
            subtree_cache[root] = total
            return total

        result: Dict[Tuple[int, int], float] = {}
        for movement_id, product_id in pairs:
            amount = count_by_id.get(product_id, 0.0)
            for child_id in children.get(product_id, ()):
                child_first = first_movement.get(child_id)
                if child_first is not None and child_first > movement_id:
                    amount += subtree(child_id)
            result[(movement_id, product_id)] = amount
        return result

    @classmethod
    def _build_catalog_movement_lines(
        cls, session: Session, rows: list, accounting: str = "all"
    ) -> List[CatalogMovementLine]:
        if not rows:
            return []

        catalog_ids = list({row[5] for row in rows})
        position_ids = [row[1] for row in rows]
        movement_by_position = {row[1]: row[0].id for row in rows}
        unit_query = (
            select(
                MovementProducts.id_movement_product,
                Product.id,
                Product.price,
            )
            .join(Product, Product.id == MovementProducts.id_product)
            .where(MovementProducts.id_movement_product.in_(position_ids))
        )
        if accounting == "included":
            unit_query = unit_query.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            unit_query = unit_query.where(Product.excluded_from_accounting == True)
        unit_rows = session.exec(unit_query).all()
        amounts = cls._unit_amounts_at_movements(
            session,
            catalog_ids,
            [(movement_by_position[pos_id], unit_id) for pos_id, unit_id, _ in unit_rows],
        )
        units_by_position: Dict[int, List[Tuple[float, Optional[float]]]] = {}
        for pos_id, unit_id, unit_price in unit_rows:
            units_by_position.setdefault(pos_id, []).append(
                (amounts.get((movement_by_position[pos_id], unit_id), 0.0), unit_price)
            )

        movement_ids = list({row[0].id for row in rows})
        recipients: Dict[int, str] = {}
        for model in (Issue, ClientIssue):
            for movement_id, fio in session.exec(
                select(model.id, Worker.fio)
                .join(Worker, Worker.id == model.id_recipient)
                .where(model.id.in_(movement_ids))
            ).all():
                recipients[movement_id] = fio
        for movement_id, client_info in session.exec(
            select(Sale.id, Sale.client_info).where(Sale.id.in_(movement_ids))
        ).all():
            if client_info:
                recipients[movement_id] = client_info
        senders: Dict[int, str] = {}
        for movement_id, client_info in session.exec(
            select(SaleReturn.id, Sale.client_info)
            .join(Sale, Sale.id == SaleReturn.id_sale)
            .where(SaleReturn.id.in_(movement_ids))
        ).all():
            if client_info:
                senders[movement_id] = client_info

        result: List[CatalogMovementLine] = []
        for (
            movement,
            pos_id,
            count,
            price,
            supplier_title,
            _cat_id,
            cat_title,
            cat_divisible,
            cat_no_fixed_capacity,
            cat_capacity,
        ) in rows:
            units = units_by_position.get(pos_id, [])
            if accounting != "all" and not units:
                continue
            divisible = bool(cat_divisible)
            fixed_divisible = bool(
                divisible and not cat_no_fixed_capacity and cat_capacity
            )
            capacity = float(cat_capacity) if fixed_divisible else 0.0
            effective_units = len(units) if accounting != "all" else int(count or 0)
            base_price = float(price or 0)
            line_cost: Optional[float] = None
            if movement.type in (MovementsType.ADMISSION, MovementsType.POSTING):
                if not units:
                    line_cost = effective_units * base_price
                else:
                    line_cost = 0.0
                    for amount, unit_price in units:
                        if unit_price is not None:
                            line_cost += unit_price
                        elif fixed_divisible:
                            line_cost += base_price * amount / capacity
                        else:
                            line_cost += base_price
                line_cost = round(line_cost, 2)
            result.append(
                CatalogMovementLine(
                    movement=movement,
                    units=effective_units,
                    amount=sum(amount for amount, _ in units),
                    price=base_price,
                    line_cost=line_cost,
                    supplier_title=supplier_title,
                    recipient=recipients.get(movement.id),
                    sender=senders.get(movement.id),
                    catalog_title=cat_title,
                    catalog_divisible=divisible,
                )
            )
        return result

    def get_catalog_movement_summary_count(
        self,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> int:
        with rx.session() as session:
            conditions = self._catalog_summary_conditions(
                session,
                date_from, date_to, incoming_storage, destination_storage,
                incoming_owner, destination_owner, exclude_canceled, category_id,
                search, movement_types, accounting,
            )
            statement = (
                select(func.count(func.distinct(ProductCatalog.id)))
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id_product_catalog == ProductCatalog.id,
                )
                .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            )
            for cond in conditions:
                statement = statement.where(cond)
            return session.exec(statement).one()

    def get_catalog_movement_summary_paginated(
        self,
        page: int = 1,
        limit: int = 20,
        count_items: int = 0,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> Tuple[int, List[tuple]]:
        total_pages = max(1, math.ceil(count_items / limit))
        skip = (max(1, page) - 1) * limit

        with rx.session() as session:
            conditions = self._catalog_summary_conditions(
                session,
                date_from, date_to, incoming_storage, destination_storage,
                incoming_owner, destination_owner, exclude_canceled, category_id,
                search, movement_types, accounting,
            )
            statement = (
                select(
                    ProductCatalog.id,
                    ProductCatalog.title,
                    ProductCatalog.unit,
                    ProductCategory.title,
                    func.count(func.distinct(Movement.id)),
                    ProductCatalog.divisible,
                    ProductCatalog.uniq,
                    ProductCatalog.capacity_unit,
                )
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id_product_catalog == ProductCatalog.id,
                )
                .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
                .outerjoin(ProductCategory, ProductCategory.id == ProductCatalog.id_category)
            )
            for cond in conditions:
                statement = statement.where(cond)
            statement = (
                statement.group_by(
                    ProductCatalog.id,
                    ProductCatalog.title,
                    ProductCatalog.unit,
                    ProductCategory.title,
                    ProductCatalog.divisible,
                    ProductCatalog.uniq,
                    ProductCatalog.capacity_unit,
                )
                .order_by(ProductCatalog.title)
                .offset(skip)
                .limit(limit)
            )

            rows = session.exec(statement).all()
            return total_pages, [
                (
                    row[0],
                    row[1],
                    row[2],
                    row[3] or "—",
                    int(row[4] or 0),
                    bool(row[5]),
                    bool(row[6]),
                    row[7],
                )
                for row in rows
            ]

    def get_catalog_movement_stats(
        self,
        catalog_ids: List[int],
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> Dict[int, Dict[int, Tuple[int, float]]]:
        if not catalog_ids:
            return {}
        conditions = _base_movement_conditions(
            date_from,
            date_to,
            incoming_storage,
            destination_storage,
            incoming_owner,
            destination_owner,
        )
        conditions.append(Movement.status != MovementsStatus.CANCELED)
        if movement_types:
            conditions.append(Movement.type.in_(movement_types))
        statement = (
            select(
                MovementProductsCatalog.id_product_catalog,
                Movement.id,
                Movement.type,
                MovementProducts.id_product,
            )
            .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .join(Product, Product.id == MovementProducts.id_product)
            .where(MovementProductsCatalog.id_product_catalog.in_(catalog_ids))
        )
        if accounting == "included":
            statement = statement.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            statement = statement.where(Product.excluded_from_accounting == True)
        for cond in conditions:
            statement = statement.where(cond)

        with rx.session() as session:
            links = session.exec(statement).all()
            amounts = self._unit_amounts_at_movements(
                session,
                catalog_ids,
                [(movement_id, product_id) for _, movement_id, _, product_id in links],
            )

        stats: Dict[int, Dict[int, Tuple[int, float]]] = {}
        for catalog_id, movement_id, movement_type, product_id in links:
            per_type = stats.setdefault(catalog_id, {})
            units, amount = per_type.get(movement_type, (0, 0.0))
            per_type[movement_type] = (
                units + 1,
                amount + amounts.get((movement_id, product_id), 0.0),
            )
        return stats

    def get_catalog_admission_prices(
        self, catalog_ids: List[int]
    ) -> Dict[int, List[Tuple[float, str]]]:
        if not catalog_ids:
            return {}
        statement = (
            select(
                MovementProductsCatalog.id_product_catalog,
                MovementProductsCatalog.price,
                Movement.date,
            )
            .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            .where(MovementProductsCatalog.id_product_catalog.in_(catalog_ids))
            .where(Movement.type.in_([MovementsType.ADMISSION, MovementsType.POSTING]))
            .where(Movement.status != MovementsStatus.CANCELED)
            .order_by(
                Movement.date.desc(),
                Movement.id.desc(),
                MovementProductsCatalog.id.desc(),
            )
        )
        result: Dict[int, List[Tuple[float, str]]] = {}
        with rx.session() as session:
            for catalog_id, price, date in session.exec(statement).all():
                result.setdefault(catalog_id, []).append((float(price or 0), date))
        return result

    def get_movements_by_catalog_count(
        self,
        catalog_id: int,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> int:
        conditions = self._movements_by_catalog_conditions(
            date_from, date_to, incoming_storage, destination_storage,
            incoming_owner, destination_owner, exclude_canceled, movement_types,
            accounting=accounting,
        )
        statement = (
            select(func.count(MovementProductsCatalog.id))
            .join(
                Movement,
                Movement.id == MovementProductsCatalog.id_movement,
            )
            .where(MovementProductsCatalog.id_product_catalog == catalog_id)
        )
        for cond in conditions:
            statement = statement.where(cond)

        with rx.session() as session:
            return session.exec(statement).one()

    def get_movements_by_catalog(
        self,
        catalog_id: int,
        page: int = 1,
        limit: Optional[int] = 20,
        count_items: int = 0,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> Tuple[int, List[CatalogMovementLine]]:
        if limit:
            total_pages = max(1, math.ceil(count_items / limit))
            skip = (max(1, page) - 1) * limit
        else:
            total_pages, skip = 1, 0

        conditions = self._movements_by_catalog_conditions(
            date_from, date_to, incoming_storage, destination_storage,
            incoming_owner, destination_owner, exclude_canceled, movement_types,
            accounting=accounting,
        )
        adm_supplier = aliased(Supplier)
        post_supplier = aliased(Supplier)
        statement = (
            select(
                Movement,
                MovementProductsCatalog.id,
                MovementProductsCatalog.count,
                MovementProductsCatalog.price,
                func.coalesce(adm_supplier.title, post_supplier.title),
                ProductCatalog.id,
                ProductCatalog.title,
                ProductCatalog.divisible,
                ProductCatalog.no_fixed_capacity,
                ProductCatalog.capacity,
            )
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id_movement == Movement.id,
            )
            .join(
                ProductCatalog,
                ProductCatalog.id == MovementProductsCatalog.id_product_catalog,
            )
            .outerjoin(Admission, Admission.id == Movement.id)
            .outerjoin(adm_supplier, adm_supplier.id == Admission.id_supplier)
            .outerjoin(Posting, Posting.id == Movement.id)
            .outerjoin(post_supplier, post_supplier.id == Posting.id_supplier)
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.destination_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_owner),
            )
            .where(MovementProductsCatalog.id_product_catalog == catalog_id)
        )
        for cond in conditions:
            statement = statement.where(cond)
        statement = statement.order_by(
            Movement.date.desc(), Movement.id.desc(), MovementProductsCatalog.id.desc()
        )
        if limit:
            statement = statement.offset(skip).limit(limit)

        with rx.session() as session:
            rows = session.exec(statement).all()
            if not rows:
                return total_pages, []
            result = self._build_catalog_movement_lines(session, rows, accounting=accounting)
            session.expunge_all()
            return total_pages, result

    def get_all_catalog_movements(
        self,
        date_from: str = "",
        date_to: str = "",
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        exclude_canceled: bool = False,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        movement_types: Optional[List[int]] = None,
        accounting: str = "all",
    ) -> List[CatalogMovementLine]:
        with rx.session() as session:
            conditions = self._catalog_summary_conditions(
                session,
                date_from, date_to, incoming_storage, destination_storage,
                incoming_owner, destination_owner, exclude_canceled, category_id,
                search, movement_types, accounting=accounting,
            )
            adm_supplier = aliased(Supplier)
            post_supplier = aliased(Supplier)
            statement = (
                select(
                    Movement,
                    MovementProductsCatalog.id,
                    MovementProductsCatalog.count,
                    MovementProductsCatalog.price,
                    func.coalesce(adm_supplier.title, post_supplier.title),
                    ProductCatalog.id,
                    ProductCatalog.title,
                    ProductCatalog.divisible,
                    ProductCatalog.no_fixed_capacity,
                    ProductCatalog.capacity,
                )
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id_movement == Movement.id,
                )
                .join(
                    ProductCatalog,
                    ProductCatalog.id == MovementProductsCatalog.id_product_catalog,
                )
                .outerjoin(Admission, Admission.id == Movement.id)
                .outerjoin(adm_supplier, adm_supplier.id == Admission.id_supplier)
                .outerjoin(Posting, Posting.id == Movement.id)
                .outerjoin(post_supplier, post_supplier.id == Posting.id_supplier)
                .options(
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.destination_storage),
                    joinedload(Movement.incoming_owner),
                    joinedload(Movement.destination_owner),
                )
            )
            for cond in conditions:
                statement = statement.where(cond)
            statement = statement.order_by(
                ProductCatalog.title.asc(),
                ProductCatalog.id.asc(),
                Movement.date.desc(),
                Movement.id.desc(),
                MovementProductsCatalog.id.desc(),
            )

            rows = session.exec(statement).all()
            if not rows:
                return []
            result = self._build_catalog_movement_lines(session, rows, accounting=accounting)
            session.expunge_all()
            return result
