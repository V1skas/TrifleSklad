import math
from collections import OrderedDict
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlmodel import Session, func, select

from TrifleSklad.declared import MovementsStatus, MovementsType, sale_line_cost
from TrifleSklad.models import (
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Owner,
    Product,
    Storage,
)
from TrifleSklad.services.reports._helpers import apply_order_by


def movement_filter_conditions(
    date_from: str = "",
    date_to: str = "",
    statuses: Optional[List[int]] = None,
    incoming_storage: Optional[str] = None,
    destination_storage: Optional[str] = None,
    incoming_owner: Optional[str] = None,
    destination_owner: Optional[str] = None,
    catalog_ids: Optional[List[int]] = None,
) -> list:
    """Список SQLAlchemy-умов фільтрації рухів за датою, статусами,
    складом/власником відправлення/призначення та позиціями каталогу."""
    conditions = []
    if date_from:
        conditions.append(Movement.date >= date_from)
    if date_to:
        conditions.append(Movement.date <= date_to)
    if statuses:
        conditions.append(Movement.status.in_(statuses))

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

    if catalog_ids:
        conditions.append(
            select(MovementProductsCatalog.id)
            .where(MovementProductsCatalog.id_movement == Movement.id)
            .where(MovementProductsCatalog.id_product_catalog.in_(catalog_ids))
            .exists()
        )
    return conditions


def reconcile_catalog_instances(movement: Movement) -> None:
    """Зводить усі посилання `.product` у позиціях руху до єдиного екземпляра
    ProductCatalog на кожен id перед збереженням."""
    seen: dict = {}
    for pc in movement.products_catalog or []:
        if pc.product is None:
            continue
        pid = pc.product.id
        if pid in seen:
            pc.product = seen[pid]
        else:
            seen[pid] = pc.product


class MovementDao:
    """Session-first запити й перебудова складу руху: сесія аргументом, БЕЗ
    commit. Використовується транзакційним шляхом повного редагування
    (`services/movement_edit.py`) — див. пояснення в `dao/product.py`.
    """

    @staticmethod
    def get_unit_ids(session: Session, movement_id: int) -> List[int]:
        """id усіх одиниць, що входять у рух (movements_products_catalog -> movements_products)."""
        statement = (
            select(MovementProducts.id_product)
            .join(
                MovementProductsCatalog,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .where(MovementProductsCatalog.id_movement == movement_id)
            .distinct()
        )
        return list(session.exec(statement).all())

    @staticmethod
    def get_movements_with_units(
        session: Session,
        unit_ids: List[int],
        *,
        after_id: Optional[int] = None,
        exclude_movement_id: Optional[int] = None,
    ) -> List[Movement]:
        """Рухи, що містять будь-яку з указаних одиниць, за зростанням id.
        `after_id` — лише рухи з БІЛЬШИМ id (конфлікт-чек редагування).

        Скасовані рухи виключаються (TS-56): відкат тепер бере джерело з
        шапки руху (`_revert_to_source`/... у `services/movement_posting.py`,
        TS-48-fix), а не реконструює його ланцюжком попередніх рухів, тож
        скасований пізніший рух більше не заважає редагувати більш ранній.
        """
        if not unit_ids:
            return []
        statement = (
            select(Movement)
            .join(MovementProductsCatalog, MovementProductsCatalog.id_movement == Movement.id)
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .where(MovementProducts.id_product.in_(unit_ids))
            .where(Movement.status != MovementsStatus.CANCELED)
        )
        if after_id is not None:
            statement = statement.where(Movement.id > after_id)
        if exclude_movement_id is not None:
            statement = statement.where(Movement.id != exclude_movement_id)
        return list(session.exec(statement.distinct().order_by(Movement.id)).all())

    @staticmethod
    def first_movement_id_for_unit(session: Session, unit_id: int) -> Optional[int]:
        """Найменший id руху, до якого одиниця взагалі входила. Ознака «осколок
        породжений саме цим рухом»: гвард редагування вже гарантував відсутність
        пізніших рухів, тож «перший == поточний» означає «більше ніде не бере участі»."""
        statement = (
            select(MovementProductsCatalog.id_movement)
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .where(MovementProducts.id_product == unit_id)
            .order_by(MovementProductsCatalog.id_movement)
            .limit(1)
        )
        return session.exec(statement).first()

    @staticmethod
    def clear_positions(session: Session, movement_id: int) -> None:
        """Видаляє позиції руху разом із рядками зв'язку — самі `products` не
        чіпає (одиниці живуть незалежно від складу руху)."""
        positions = session.exec(
            select(MovementProductsCatalog).where(MovementProductsCatalog.id_movement == movement_id)
        ).all()
        for position in positions:
            # Спершу рвемо зв'язки (secondary-рядки), потім видаляємо позицію:
            # інакше явне видалення рядків зв'язку конфліктує з каскадом
            # relationship і SQLAlchemy лається на «0 rows matched».
            position.products = []
            session.add(position)
        session.flush()
        for position in positions:
            session.delete(position)
        session.flush()

    @staticmethod
    def rebuild_positions(
        session: Session,
        movement: Movement,
        units: Sequence[Product],
        prices: Dict[int, float],
        *,
        catalog_meta: Dict[int, Tuple[bool, int]],
    ) -> float:
        """Перебудовує позиції руху за підсумковим переліком одиниць, групуючи їх
        за `id_product_catalog`; ціна позиції береться з `prices` за id каталогу.

        Повертає `total_cost` за правилами типу руху: продаж — через
        `declared.sale_line_cost` (частина подільної одиниці оплачується
        пропорційно), повернення продажу — сума компенсацій по позиціях, решта
        типів вартості не несуть. Для постачання не використовується — там
        позиції з кількістю й цінами задає користувач у формі.
        """
        grouped: "OrderedDict[int, List[Product]]" = OrderedDict()
        for unit in units:
            grouped.setdefault(unit.id_product_catalog, []).append(unit)

        total_cost = 0.0
        for catalog_id, catalog_units in grouped.items():
            price = float(prices.get(catalog_id, 0.0))
            position = MovementProductsCatalog(
                id_movement=movement.id,
                id_product_catalog=catalog_id,
                count=len(catalog_units),
                price=price,
                products=list(catalog_units),
            )
            session.add(position)

            if movement.type == MovementsType.SALE:
                divisible, capacity = catalog_meta.get(catalog_id, (False, 0))
                total_cost += sale_line_cost(
                    price, [(unit.count, divisible, capacity) for unit in catalog_units]
                )
            elif movement.type == MovementsType.SALE_RETURN:
                total_cost += price

        session.flush()
        return round(total_cost, 2)

    @staticmethod
    def get_by_type_paginated(
        session: Session,
        type: int,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> Tuple[int, List[Movement]]:
        conditions = movement_filter_conditions(
            date_from,
            date_to,
            statuses,
            incoming_storage,
            destination_storage,
            incoming_owner,
            destination_owner,
            catalog_ids,
        )
        count_stmt = select(func.count(Movement.id)).where(Movement.type == type)
        for cond in conditions:
            count_stmt = count_stmt.where(cond)

        total = session.exec(count_stmt).one()
        total_pages = max(1, math.ceil(total / limit))
        skip = (max(1, page) - 1) * limit

        inc_storage = aliased(Storage)
        dst_storage = aliased(Storage)
        inc_owner = aliased(Owner)
        dst_owner = aliased(Owner)

        statement = (
            select(Movement)
            .outerjoin(inc_storage, Movement.id_incoming_storage == inc_storage.id)
            .outerjoin(dst_storage, Movement.id_destination_storage == dst_storage.id)
            .outerjoin(inc_owner, Movement.id_incoming_owner == inc_owner.id)
            .outerjoin(dst_owner, Movement.id_destination_owner == dst_owner.id)
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_storage),
                joinedload(Movement.destination_owner),
            )
            .where(Movement.type == type)
        )
        for cond in conditions:
            statement = statement.where(cond)

        sort_map = {
            "id": Movement.id,
            "date": Movement.date,
            "incoming_storage": func.lower(func.coalesce(inc_storage.title, "")),
            "incoming_owner": func.lower(func.coalesce(inc_owner.title, "")),
            "destination_storage": func.lower(func.coalesce(dst_storage.title, "")),
            "destination_owner": func.lower(func.coalesce(dst_owner.title, "")),
            "status": Movement.status,
        }
        statement = (
            apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=Movement.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            )
            .offset(skip)
            .limit(limit)
        )
        return total_pages, list(session.exec(statement).all())

    @staticmethod
    def get_by_id_with_product_storage_owner(
        session: Session, id: int
    ) -> Optional[Movement]:
        statement = (
            select(Movement)
            .options(
                selectinload(Movement.products_catalog).options(
                    joinedload(MovementProductsCatalog.product),
                    selectinload(MovementProductsCatalog.products),
                ),
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_owner),
                joinedload(Movement.destination_storage),
            )
            .where(Movement.id == id)
        )
        return session.exec(statement).one_or_none()

    @staticmethod
    def get_history_by_product_id(session: Session, product_id: int) -> List[Movement]:
        statement = (
            select(Movement)
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id_movement == Movement.id,
            )
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.destination_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_owner),
            )
            .where(MovementProducts.id_product == product_id)
            .distinct()
            .order_by(Movement.date.asc(), Movement.id.asc())
        )
        return list(session.exec(statement).all())
