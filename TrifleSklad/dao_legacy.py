from collections import OrderedDict
from typing import Dict, List, NamedTuple, Optional, Tuple

import reflex as rx
import math

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlmodel import select, func, or_, and_, update

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import (
    AdmissionCreated,
    AdmissionDeleted,
    AdmissionUpdated,
    ClientIssueCreated,
    ClientIssueUpdated,
    IssueCreated,
    IssueUpdated,
    PostingCreated,
    PostingDeleted,
    PostingUpdated,
    SaleCreated,
    SaleReturnCreated,
    SaleReturnUpdated,
    SaleUpdated,
    movement_actions_for,
)
from TrifleSklad.audit.base import LineChange
from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.audit.labels import (
    diff_position_lines,
    diff_unit_lines,
    movement_position_label,
    movement_position_title,
    movement_view,
    snapshot_position_lines,
    snapshot_unit_rows,
)
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType, measure_unit, sale_line_cost
from TrifleSklad.models import (
    Admission,
    ClientIssue,
    Issue,
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    NDSRate,
    Owner,
    PaymentType,
    Posting,
    Product,
    ProductCatalog,
    ProductCategory,
    Sale,
    SaleReturn,
    Storage,
    Supplier,
    User,
    Worker,
)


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
    """Список SQLAlchemy-умов фільтрації рухів за датою (рядок ISO), статусами,
    (контекстно) складом/власником відправлення/призначення та позиціями каталогу,
    що входять до руху.
    Спільний для всіх типів руху (поступлення/списання/переміщення/видача/продаж).
    Значення складу/власника — рядок id; "" / "all" / None означають «без фільтра».
    `catalog_ids` — рух проходить фільтр, якщо містить хоча б одну з цих позицій
    каталогу (корельований EXISTS по movements_products_catalog)."""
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


def _reconcile_catalog_instances(movement: Movement) -> None:
    """Кілька позицій однієї позиції каталогу (напр. ТМЦ без фіксованої ємності,
    доданий двічі) можуть нести РІЗНІ detached-екземпляри ProductCatalog з
    однаковим PK — діалог перечитує список каталогу на кожній вставці. SQLAlchemy
    не дозволяє два об'єкти з однаковою identity в одній сесії (InvalidRequestError
    під час `session.add`). Зводимо всі посилання `.product` до єдиного екземпляра
    на кожен id перед збереженням."""
    seen: dict = {}
    for pc in movement.products_catalog or []:
        if pc.product is None:
            continue
        pid = pc.product.id
        if pid in seen:
            pc.product = seen[pid]
        else:
            seen[pid] = pc.product


def _apply_order_by(
    statement,
    sort_map: dict,
    sort_specs: Optional[List[Tuple[str, str]]] = None,
    tie_breaker_col = None,
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
    default_col: str = "id",
    default_dir: str = "desc",
):
    clauses = []
    if not sort_specs and sort_by:
        sort_specs = [(sort_by, sort_dir or default_dir)]

    if sort_specs:
        for col_name, direction in sort_specs:
            if col_name in sort_map:
                expr = sort_map[col_name]
                dir_lower = (direction or "asc").lower()
                order_clause = expr.asc() if dir_lower == "asc" else expr.desc()
                clauses.append(order_clause)

    if not clauses:
        default_expr = sort_map.get(default_col, tie_breaker_col)
        if default_expr is not None:
            order_clause = default_expr.asc() if default_dir.lower() == "asc" else default_expr.desc()
            clauses.append(order_clause)

    if tie_breaker_col is not None:
        has_id_spec = bool(sort_specs and any(c == "id" for c, _ in sort_specs))
        if not has_id_spec:
            clauses.append(tie_breaker_col.desc())

    return statement.order_by(*clauses)


class MovementDAO:
    @classmethod
    def get_all(cls) -> List[Movement]:
        statement = select(Movement)

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def get_by_id(cls, id: str) -> Optional[Movement]:
        statement = select(Movement).where(Movement.id == id)

        with rx.session() as session:
            movement = session.exec(statement).one_or_none()

            if movement:
                session.expunge(movement)
            return movement

    @classmethod
    def get_all_by_type(cls, movement_type: int) -> List[Movement]:
        statement = select(Movement).where(Movement.type == movement_type)

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def get_all_with_storage_owner(cls) -> List[Movement]:
        statement = select(Movement).options(
            joinedload(Movement.incoming_storage), joinedload(Movement.incoming_owner)
        )

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def get_all_by_type_with_storage_owner(cls, type: int) -> List[Movement]:
        statement = (
            select(Movement)
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_storage),
                joinedload(Movement.destination_owner),
            )
            .where(Movement.type == type)
        )

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def get_by_type_paginated(
        cls,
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
    ) -> tuple[int, List[Movement]]:
        """Сторінкований перелік рухів одного типу з фільтром за датою/статусами,
        складом/власником та позиціями каталогу. Дата — рядок ISO 'YYYY-MM-DD'."""
        conditions = movement_filter_conditions(
            date_from, date_to, statuses,
            incoming_storage, destination_storage, incoming_owner, destination_owner,
            catalog_ids,
        )

        count_stmt = select(func.count(Movement.id)).where(Movement.type == type)
        for cond in conditions:
            count_stmt = count_stmt.where(cond)

        inc_storage = aliased(Storage)
        dst_storage = aliased(Storage)
        inc_owner = aliased(Owner)
        dst_owner = aliased(Owner)

        with rx.session() as session:
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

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
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=Movement.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)

            movements = session.exec(statement).all()
            if len(movements) > 0:
                session.expunge_all()
            return total_pages, list(movements)

    @classmethod
    def get_by_id_with_product_storage_owner(cls, id: str) -> Optional[Movement]:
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

        with rx.session() as session:
            movement = session.exec(statement).one_or_none()

            if movement:
                session.expunge_all()
            return movement

    @classmethod
    def add_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                movement: Movement = Movement()
                movement.id_incoming_owner = form_data.get("id_incoming_owner")
                movement.id_incoming_storage = form_data.get("id_incoming_storage")
                movement.id_destination_owner = form_data.get("id_destination_owner")
                movement.id_destination_storage = form_data.get(
                    "id_destination_storage"
                )
                movement.type = form_data.get("type")
                movement.date = form_data.get("date")
                movement.comment = form_data.get("comment")
                movement.status = form_data.get("status")
                movement.total_cost = 0.0
                movement.id_user = form_data["id_user"]

                products_catalog: List[ProductCatalog] = []
                movement_products_catalog: List[MovementProductsCatalog] = []
                products_list: List[Product] = form_data.get("movement_products_list")

                for product in products_list:
                    if product.product_catalog not in products_catalog:
                        products_catalog.append(
                            product.product_catalog
                        )  # FUTURES: можно оптимизировать

                for product_catalog in products_catalog:
                    movement_product_catalog: MovementProductsCatalog = (
                        MovementProductsCatalog(
                            id_movement=movement.id,
                            id_product_catalog=product_catalog.id,
                            count=0,
                            products=[],
                        )
                    )
                    for product in products_list:
                        if product.id_product_catalog == product_catalog.id:
                            movement_product_catalog.products.append(product)
                            movement_product_catalog.count += 1
                    movement_products_catalog.append(movement_product_catalog)

                movement.products_catalog = movement_products_catalog

                session.add(movement)
                session.flush()

                Created, _, _ = movement_actions_for(movement.type)
                position_lines = diff_position_lines(
                    None, movement.products_catalog, session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title, label=movement_position_label,
                )
                record_action(
                    session, actor_login, movement.id, Created.for_create(movement, session, lines=position_lines)
                )

                session.commit()

                return True, "Движение товара успешно добавлено", movement.id

        except IntegrityError as e:
            return False, "Ошибка: Движение товара не может быть добавлено", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1

    @classmethod
    def edit_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                movement = session.get(Movement, form_data["id"])

                if movement is None:
                    return False, "Ошибка: Движение товара не найдено", -1

                _, Updated, _ = movement_actions_for(movement.type)
                old_snapshot = Updated.snapshot(movement)

                for key, value in form_data.items():
                    setattr(movement, key, value)

                record_action(
                    session, actor_login, movement.id, Updated.from_diff(old_snapshot, movement, session)
                )

                session.commit()
                session.refresh(movement)
                return True, "Движение товара успешно изменено", movement.id

        except IntegrityError as e:
            return False, "Ошибка: Единица товара не может быть изменена", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1

    @classmethod
    def cancel_movement(cls, id: int, actor_login: str, reason: str = "") -> tuple[bool, str]:
        try:
            with rx.session() as session:
                movement = session.get(Movement, id)

                if movement is None:
                    return False, "Ошибка: Движение товара не найдено"

                _, Updated, _ = movement_actions_for(movement.type)
                old_snapshot = Updated.snapshot(movement)

                movement.status = MovementsStatus.CANCELED

                record_action(
                    session,
                    actor_login,
                    movement.id,
                    Updated.from_diff(old_snapshot, movement, session, reason=reason.strip()),
                )

                session.commit()
                return True, "Движение товара успешно отменено"

        except IntegrityError:
            return False, "Ошибка: Движение товара не может быть отменено"
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}"
        except Exception as e:
            return False, f"Ошибка: {str(e)}"

    @classmethod
    def get_with_products_from_id(
        cls, product_ids: List[int], from_movement_id: int
    ) -> List[Movement]:
        """Пізніші рухи (з БІЛЬШИМ id, поточний рух виключено), у які входять
        указані товари, відсортовані за зростанням id (порядку створення).

        Скасовані рухи виключаються (TS-56, той самий принцип, що й
        `dao/movement.py::MovementDao.get_movements_with_units`) — відкат тепер
        бере джерело з шапки руху, а не реконструює його ланцюжком, тож
        скасований пізніший рух більше не заважає скасуванню/видаленню
        раннього."""
        if len(product_ids) == 0:
            return []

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
            .where(MovementProducts.id_product.in_(product_ids))
            .where(Movement.id > from_movement_id)
            .where(Movement.status != MovementsStatus.CANCELED)
            .distinct()
            .order_by(Movement.id)
        )

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def get_history_by_product_id(cls, product_id: int) -> List[Movement]:
        """Історія руху однієї одиниці ТМЦ: усі рухи, до яких вона входить
        (через MovementProducts), із підвантаженими місцями/власниками, у порядку
        створення (id за зростанням). Для детальної сторінки одиниці."""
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

        with rx.session() as session:
            movements = session.exec(statement).all()

            if len(movements) > 0:
                session.expunge_all()
            return list(movements)

    @classmethod
    def restore_products_to_previous_location(
        cls, product_ids: List[int], current_movement_id: int
    ) -> tuple[bool, str]:
        """Повертає одиниці в джерело самого руху `current_movement_id` —
        `id_incoming_storage`/`id_incoming_owner`.

        Під інваріантом «у русі лише ТМЦ того складу й власника, що в шапці»
        (забезпечується діалогом вибору при створенні) шапка й є достовірним
        «звідки» для кожної одиниці. Раніше метод реконструював попереднє місце
        обходом ланцюжка рухів — це ламалося на даних, що порушують інваріант.
        Для повернення (RETURN) `id_incoming_owner` не задано — тоді змінюється
        лише склад, кожна одиниця зберігає свого власника."""
        if len(product_ids) == 0:
            return True, "Нет единиц для возврата"
        try:
            with rx.session() as session:
                movement = session.get(Movement, current_movement_id)
                if movement is None:
                    return False, "Помилка: рух не знайдено"
                for product_id in product_ids:
                    product = session.get(Product, product_id)
                    if product is None:
                        continue
                    product.id_storage = movement.id_incoming_storage
                    if movement.id_incoming_owner is not None:
                        product.id_owner = movement.id_incoming_owner
                    session.add(product)

                session.commit()
                return True, "Единицы товара возвращены в источник движения"

        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}"


class MovementProductsCatalogDAO:
    @classmethod
    def get_all(cls) -> List[MovementProductsCatalog]:
        statement = select(MovementProductsCatalog)

        with rx.session() as session:
            movement_products_catalogs = session.exec(statement).all()

            if len(movement_products_catalogs) > 0:
                session.expunge_all()
            return list(movement_products_catalogs)

    @classmethod
    def get_by_id(cls, id: str) -> Optional[MovementProductsCatalog]:
        statement = select(MovementProductsCatalog).where(
            MovementProductsCatalog.id == id
        )

        with rx.session() as session:
            movement_products_catalog = session.exec(statement).one_or_none()

            if movement_products_catalog:
                session.expunge(movement_products_catalog)
            return movement_products_catalog

    @classmethod
    def add_one(cls, form_data: dict) -> tuple[bool, str, int]:
        movement_products_catalog = MovementProductsCatalog(**form_data)

        try:
            with rx.session() as session:
                session.add(movement_products_catalog)
                session.commit()
                session.refresh(movement_products_catalog)
                return True, "Товар успешно добавлен", movement_products_catalog.id

        except IntegrityError as e:
            return False, "Ошибка: Товар не может быть добавлен", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1

    @classmethod
    def edit_one(cls, form_data: dict) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                movement_products_catalog = session.get(
                    MovementProductsCatalog, form_data["id"]
                )

                if movement_products_catalog is None:
                    return False, "Ошибка: Движение товара не найдено", -1

                for key, value in form_data.items():
                    setattr(movement_products_catalog, key, value)

                session.commit()
                session.refresh(movement_products_catalog)
                return (
                    True,
                    "Движение товара успешно изменено",
                    movement_products_catalog.id,
                )

        except IntegrityError as e:
            return False, "Ошибка: Единица товара не может быть изменена", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1


class _BaseReceiptDAO:
    """Спільна DAO-логіка для первинних приходів на склад: `Admission` (Постачання)
    та `Posting` (Оприбуткування поза постачанням)."""

    MODEL = Admission
    AUDIT_CREATED = AdmissionCreated
    AUDIT_UPDATED = AdmissionUpdated
    AUDIT_DELETED = AdmissionDeleted
    ENTITY_GENITIVE = "Постачання"
    MSG_ADDED = "Постачання успішно додано!"
    MSG_ADD_ERR = "Помилка! Постачання не може бути додано."
    MSG_NOT_FOUND = "Помилка! Постачання не знайдено."
    MSG_EDITED = "Постачання успішно змінено!"
    MSG_EDIT_ERR = "Помилка! Постачання не може бути змінено."
    MSG_DELETED = "Постачання успішно видалено!"
    MSG_DELETE_ERR = "Помилка! Постачання не може бути видалено."
    MSG_DELETE_USED = (
        "Помилка! Постачання не може бути видалено, оскільки товари вже використовуються в інших рухах."
    )
    MSG_DUP_INVOICE = "Постачання з таким номером накладної оплати вже існує!"

    @classmethod
    def get_all(cls):
        statement = select(cls.MODEL)
        with rx.session() as session:
            return session.exec(statement).all()

    @classmethod
    def get_all_with_all_relationship(cls):
        m = cls.MODEL
        statement = select(m).options(
            joinedload(m.supplier),
            joinedload(m.payment_type),
            joinedload(m.nds_rate),
            joinedload(m.movement).options(
                selectinload(Movement.products_catalog).options(
                    joinedload(MovementProductsCatalog.product),
                    selectinload(MovementProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                        joinedload(Product.owner),
                        joinedload(Product.storage),
                    ),
                ),
                joinedload(Movement.destination_storage),
                joinedload(Movement.destination_owner),
            ),
        )
        with rx.session() as session:
            items = session.exec(statement).all()
            if len(items) > 0:
                session.expunge_all()
            return list(items)

    @classmethod
    def get_all_with_supplier_movement_storage_owner(cls):
        m = cls.MODEL
        statement = select(m).options(
            joinedload(m.supplier),
            joinedload(m.payment_type),
            joinedload(m.nds_rate),
            joinedload(m.movement).options(
                joinedload(Movement.destination_storage),
                joinedload(Movement.destination_owner),
            ),
        )
        with rx.session() as session:
            items = session.exec(statement).all()
            if len(items) > 0:
                session.expunge_all()
            return list(items)

    @classmethod
    def get_paginated(
        cls,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        destination_owner: Optional[str] = None,
        supplier: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ):
        m = cls.MODEL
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
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

        receipt_conditions = []
        if supplier and supplier not in ("", "all"):
            if supplier == "none":
                receipt_conditions.append(m.id_supplier.is_(None))
            else:
                try:
                    receipt_conditions.append(m.id_supplier == int(supplier))
                except (TypeError, ValueError):
                    pass

        with rx.session() as session:
            count_stmt = select(func.count(m.id)).where(m.id.in_(movement_ids))
            for cond in receipt_conditions:
                count_stmt = count_stmt.where(cond)
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

            statement = (
                select(m)
                .join(Movement, m.id == Movement.id)
                .outerjoin(Supplier, m.id_supplier == Supplier.id)
                .outerjoin(Storage, Movement.id_destination_storage == Storage.id)
                .outerjoin(Owner, Movement.id_destination_owner == Owner.id)
                .outerjoin(PaymentType, m.id_payment_type == PaymentType.id)
                .options(
                    joinedload(m.supplier),
                    joinedload(m.payment_type),
                    joinedload(m.nds_rate),
                    joinedload(m.movement).options(
                        joinedload(Movement.destination_storage),
                        joinedload(Movement.destination_owner),
                    ),
                )
                .where(m.id.in_(movement_ids))
            )
            for cond in receipt_conditions:
                statement = statement.where(cond)

            sort_map = {
                "id": m.id,
                "date": Movement.date,
                "supplier": func.lower(func.coalesce(Supplier.title, "")),
                "storage": func.lower(func.coalesce(Storage.title, "")),
                "owner": func.lower(func.coalesce(Owner.title, "")),
                "payment_type": func.lower(func.coalesce(PaymentType.title, "")),
                "total_cost": func.coalesce(Movement.total_cost, 0.0),
                "flag_nds": m.flag_nds,
                "status": Movement.status,
            }
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=m.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)
            items = session.exec(statement).all()
            if len(items) > 0:
                session.expunge_all()
            return total_pages, list(items)

    @classmethod
    def get_by_id(cls, id: str):
        m = cls.MODEL
        statement = select(m).where(m.id == id)
        with rx.session() as session:
            item = session.exec(statement).one_or_none()
            if item:
                session.expunge(item)
            return item

    @classmethod
    def get_by_id_with_all_relationship(cls, id: str):
        m = cls.MODEL
        statement = (
            select(m)
            .options(
                joinedload(m.supplier),
                joinedload(m.payment_type),
                joinedload(m.nds_rate),
                joinedload(m.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products).options(
                            joinedload(Product.product_catalog),
                            joinedload(Product.owner),
                            joinedload(Product.storage),
                        ),
                    ),
                    joinedload(Movement.destination_storage),
                    joinedload(Movement.destination_owner),
                ),
            )
            .where(m.id == id)
        )
        with rx.session() as session:
            item = session.exec(statement).one_or_none()
            if item:
                session.expunge(item)
            return item

    @classmethod
    def get_by_id_with_supplier_movement_product_storage_owner(cls, id: str):
        m = cls.MODEL
        statement = (
            select(m)
            .options(
                joinedload(m.supplier),
                joinedload(m.payment_type),
                joinedload(m.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                    ),
                    joinedload(Movement.destination_storage),
                    joinedload(Movement.destination_owner),
                ),
            )
            .where(m.id == id)
        )
        with rx.session() as session:
            item = session.exec(statement).one_or_none()
            if item:
                session.expunge(item)
            return item

    @staticmethod
    def normalize_invoice_number(invoice_number: Optional[str]) -> Optional[str]:
        """Повертає очищений від пробілів номер накладної або None, якщо значення порожнє."""
        if invoice_number is None:
            return None
        stripped = invoice_number.strip()
        return stripped if stripped else None

    @classmethod
    def is_invoice_number_exists(cls, invoice_number: Optional[str], exclude_id: Optional[int] = None) -> bool:
        normalized = cls.normalize_invoice_number(invoice_number)
        if normalized is None:
            return False

        m = cls.MODEL
        statement = select(m).where(func.trim(m.invoice_number) == normalized)
        if exclude_id is not None:
            statement = statement.where(m.id != exclude_id)

        with rx.session() as session:
            return session.exec(statement).first() is not None

    @classmethod
    def add_one(cls, receipt, actor_login: str) -> tuple[bool, str, int]:
        m = cls.MODEL
        try:
            receipt.invoice_number = cls.normalize_invoice_number(receipt.invoice_number)
            _reconcile_catalog_instances(receipt.movement)
            with rx.session() as session:
                if receipt.invoice_number is not None:
                    dup_stmt = select(m.id).where(
                        func.trim(m.invoice_number) == receipt.invoice_number
                    )
                    if session.exec(dup_stmt).first() is not None:
                        return False, cls.MSG_DUP_INVOICE, -1

                session.expire_on_commit = False
                session.add(receipt)
                session.flush()

                position_lines = diff_position_lines(
                    None,
                    receipt.movement.products_catalog,
                    session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title,
                    label=movement_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    receipt.id,
                    cls.AUDIT_CREATED.for_create(
                        movement_view(receipt), session, lines=position_lines
                    ),
                )

                session.commit()
                return True, cls.MSG_ADDED, receipt.id

        except IntegrityError:
            return False, cls.MSG_ADD_ERR, -1
        except SQLAlchemyError:
            return False, "Системна помилка!", -1

    @classmethod
    def edit_one(
        cls,
        receipt,
        actor_login: str,
        reason: str = "",
        removed_line_ids: Optional[List[int]] = None,
    ) -> tuple[bool, str, int]:
        m = cls.MODEL
        try:
            receipt.invoice_number = cls.normalize_invoice_number(receipt.invoice_number)
            _reconcile_catalog_instances(receipt.movement)
            with rx.session() as session:
                old_receipt = session.get(m, receipt.id)
                if old_receipt is None:
                    return False, cls.MSG_NOT_FOUND, -1
                if receipt.invoice_number is not None:
                    dup_stmt = select(m.id).where(
                        func.trim(m.invoice_number) == receipt.invoice_number,
                        m.id != receipt.id,
                    )
                    if session.exec(dup_stmt).first() is not None:
                        return False, cls.MSG_DUP_INVOICE, -1
                old_snapshot = cls.AUDIT_UPDATED.snapshot(movement_view(old_receipt))
                old_positions = snapshot_position_lines(old_receipt.movement.products_catalog)
                old_units = [
                    product
                    for position in old_receipt.movement.products_catalog
                    for product in position.products
                ]
                old_unit_rows = snapshot_unit_rows(old_units)

                for line_id in removed_line_ids or []:
                    flag, text = cls._delete_line_in_session(session, line_id)
                    if not flag:
                        return False, text, -1

                merged = session.merge(receipt)
                session.flush()

                kept_unit_ids = {
                    product.id
                    for position in merged.movement.products_catalog
                    for product in position.products
                }
                for unit in old_units:
                    if unit.id not in kept_unit_ids:
                        session.delete(session.get(Product, unit.id))
                session.flush()

                new_unit_rows = snapshot_unit_rows(
                    [
                        product
                        for position in merged.movement.products_catalog
                        for product in position.products
                    ]
                )
                position_lines = diff_position_lines(
                    old_positions,
                    merged.movement.products_catalog,
                    session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title,
                    label=movement_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    merged.id,
                    cls.AUDIT_UPDATED.from_diff(
                        old_snapshot,
                        movement_view(merged),
                        session,
                        reason=reason,
                        lines=position_lines + diff_unit_lines(old_unit_rows, new_unit_rows, session),
                    ),
                )

                session.commit()
                return True, cls.MSG_EDITED, receipt.id

        except IntegrityError:
            return False, cls.MSG_EDIT_ERR, -1
        except SQLAlchemyError:
            return False, "Системна помилка!", -1

    @classmethod
    def can_edit_products(cls, id: int) -> bool:
        with rx.session() as session:
            movements_products_catalog = session.exec(
                select(MovementProductsCatalog).where(
                    MovementProductsCatalog.id_movement == id
                )
            ).all()
            if not movements_products_catalog:
                return True
            products_in_movement = session.exec(
                select(MovementProducts).where(
                    MovementProducts.id_movement_product.in_(
                        [mpc.id for mpc in movements_products_catalog]
                    )
                )
            ).all()
            other_movements_with_current_products = session.exec(
                select(MovementProducts)
                .where(
                    MovementProducts.id_product.in_(
                        [pim.id_product for pim in products_in_movement]
                    )
                )
                .where(
                    MovementProducts.id_movement_product.not_in(
                        [mpc.id for mpc in movements_products_catalog]
                    )
                )
            ).all()
            return len(other_movements_with_current_products) == 0

    @classmethod
    def _delete_line_in_session(
        cls, session, id_movement_products_catalog: int, *, actor_login: Optional[str] = None
    ) -> tuple[bool, str]:
        mpc: Optional[MovementProductsCatalog] = session.get(
            MovementProductsCatalog, id_movement_products_catalog
        )
        if mpc is None:
            return False, "Помилка! Позицію не знайдено."

        products_in_line: List[MovementProducts] = session.exec(
            select(MovementProducts).where(MovementProducts.id_movement_product == mpc.id)
        ).all()
        products: List[Product] = session.exec(
            select(Product).where(Product.id.in_([p.id_product for p in products_in_line]))
        ).all()

        other_movements_with_current_products = session.exec(
            select(MovementProducts)
            .where(MovementProducts.id_product.in_([p.id for p in products]))
            .where(MovementProducts.id_movement_product != mpc.id)
        ).all()
        if len(other_movements_with_current_products) > 0:
            return (
                False,
                "Помилка! Позицію не можна видалити, оскільки товар вже використовується в іншому русі.",
            )

        if actor_login is not None:
            removed_line = LineChange(
                kind="removed",
                title=movement_position_title(mpc, session),
                old=movement_position_label(mpc, session),
            )
            record_action(
                session, actor_login, mpc.id_movement, cls.AUDIT_UPDATED(lines=[removed_line])
            )

        for item in products_in_line:
            session.delete(item)
        for item in products:
            session.delete(item)
        session.delete(mpc)
        session.flush()
        return True, "Позицію видалено!"

    @classmethod
    def delete_product_line(cls, id_movement_products_catalog: int, actor_login: str) -> tuple[bool, str]:
        try:
            with rx.session() as session:
                flag, text = cls._delete_line_in_session(
                    session, id_movement_products_catalog, actor_login=actor_login
                )
                if not flag:
                    return False, text
                session.commit()
                return True, text

        except IntegrityError:
            return False, "Помилка! Позицію не може бути видалено."
        except SQLAlchemyError:
            return False, "Системна помилка!"

    @classmethod
    def delete_one(cls, id: int, actor_login: str, reason: str = "") -> tuple[bool, str]:
        m = cls.MODEL
        try:
            with rx.session() as session:
                receipt = session.get(m, id)
                movement: Movement = session.get(Movement, id)
                movements_products_catalog: Optional[List[MovementProductsCatalog]] = (
                    session.exec(
                        select(MovementProductsCatalog).where(
                            MovementProductsCatalog.id_movement == id
                        )
                    ).all()
                )
                products_in_movement: Optional[List[MovementProducts]] = session.exec(
                    select(MovementProducts).where(
                        MovementProducts.id_movement_product.in_(
                            [mpc.id for mpc in movements_products_catalog]
                        )
                    )
                ).all()
                products: Optional[List[Product]] = session.exec(
                    select(Product).where(
                        Product.id.in_(
                            [product.id_product for product in products_in_movement]
                        )
                    )
                ).all()

                other_movements_with_current_products: Optional[
                    List[MovementProducts]
                ] = session.exec(
                    select(MovementProducts)
                    .where(
                        MovementProducts.id_product.in_(
                            [product.id for product in products]
                        )
                    )
                    .where(
                        MovementProducts.id_movement_product.not_in(
                            [mpc.id for mpc in movements_products_catalog]
                        )
                    )
                ).all()

                if receipt is None:
                    return False, cls.MSG_NOT_FOUND

                if len(other_movements_with_current_products) > 0:
                    return False, cls.MSG_DELETE_USED

                deleted_action = cls.AUDIT_DELETED.for_delete(
                    movement_view(receipt),
                    session,
                    reason=reason.strip(),
                    lines=[
                        LineChange(
                            kind="removed",
                            title=movement_position_title(mpc, session),
                            old=movement_position_label(mpc, session),
                        )
                        for mpc in movements_products_catalog
                    ],
                )
                record_action(session, actor_login, id, deleted_action)

                for item in products_in_movement:
                    session.delete(item)
                for item in movements_products_catalog:
                    session.delete(item)
                session.delete(receipt)
                session.delete(movement)

                for item in products:
                    session.delete(item)
                session.commit()
                return True, cls.MSG_DELETED

        except IntegrityError:
            return False, cls.MSG_DELETE_ERR
        except SQLAlchemyError:
            return False, "Системна помилка!"
        except Exception:
            return False, "Системна помилка!"


class AdmissionDAO(_BaseReceiptDAO):
    MODEL = Admission
    AUDIT_CREATED = AdmissionCreated
    AUDIT_UPDATED = AdmissionUpdated
    AUDIT_DELETED = AdmissionDeleted


class PostingDAO(_BaseReceiptDAO):
    """DAO для оприбуткувань поза постачанням (MovementsType.POSTING)."""

    MODEL = Posting
    AUDIT_CREATED = PostingCreated
    AUDIT_UPDATED = PostingUpdated
    AUDIT_DELETED = PostingDeleted
    ENTITY_GENITIVE = "Оприбуткування"
    MSG_ADDED = "Оприбуткування успішно додано!"
    MSG_ADD_ERR = "Помилка! Оприбуткування не може бути додано."
    MSG_NOT_FOUND = "Помилка! Оприбуткування не знайдено."
    MSG_EDITED = "Оприбуткування успішно змінено!"
    MSG_EDIT_ERR = "Помилка! Оприбуткування не може бути змінено."
    MSG_DELETED = "Оприбуткування успішно видалено!"
    MSG_DELETE_ERR = "Помилка! Оприбуткування не може бути видалено."
    MSG_DELETE_USED = (
        "Помилка! Оприбуткування не може бути видалено, оскільки товари вже використовуються в інших рухах."
    )
    MSG_DUP_INVOICE = "Оприбуткування з таким номером накладної вже існує!"


class IssueDAO:
    @classmethod
    def get_all(cls) -> List[Issue]:
        statement = select(Issue)

        with rx.session() as session:
            issues = session.exec(statement).all()

            if len(issues) > 0:
                session.expunge_all()
            return list(issues)

    @classmethod
    def get_all_with_all_relationship(cls) -> List[Issue]:
        statement = select(Issue).options(
            joinedload(Issue.movement).options(
                selectinload(Movement.products_catalog).options(
                    joinedload(MovementProductsCatalog.product),
                    selectinload(MovementProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                        joinedload(Product.owner),
                        joinedload(Product.storage),
                    ),
                ),
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
            ),
            joinedload(Issue.recipient),
        )

        with rx.session() as session:
            issues = session.exec(statement).all()

            if len(issues) > 0:
                session.expunge_all()
            return list(issues)

    @classmethod
    def get_paginated(
        cls,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        incoming_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        site: Optional[str] = None,
        recipient: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> tuple[int, List[Issue]]:
        # Місце призначення видачі (площадка/відділ) — це destination_storage руху.
        conditions = movement_filter_conditions(
            date_from, date_to, statuses,
            incoming_storage=incoming_storage,
            destination_storage=site,
            incoming_owner=incoming_owner,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

        # Фільтр за відповідальним (отримувачем) — на таблиці Issue.
        issue_conditions = []
        if recipient and recipient not in ("", "all"):
            try:
                issue_conditions.append(Issue.id_recipient == int(recipient))
            except (TypeError, ValueError):
                pass

        with rx.session() as session:
            count_stmt = select(func.count(Issue.id)).where(Issue.id.in_(movement_ids))
            for cond in issue_conditions:
                count_stmt = count_stmt.where(cond)
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

            statement = (
                select(Issue)
                .join(Movement, Issue.id == Movement.id)
                .outerjoin(Storage, Movement.id_destination_storage == Storage.id)
                .outerjoin(Worker, Issue.id_recipient == Worker.id)
                .options(
                    joinedload(Issue.movement).options(
                        joinedload(Movement.incoming_storage),
                        joinedload(Movement.incoming_owner),
                        joinedload(Movement.destination_storage),
                    ),
                    joinedload(Issue.recipient),
                )
                .where(Issue.id.in_(movement_ids))
            )
            for cond in issue_conditions:
                statement = statement.where(cond)

            sort_map = {
                "id": Issue.id,
                "date": Movement.date,
                "destination_storage": func.lower(func.coalesce(Storage.title, "")),
                "recipient": func.lower(func.coalesce(Worker.fio, "")),
                "status": Movement.status,
            }
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=Issue.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)
            issues = session.exec(statement).all()
            if len(issues) > 0:
                session.expunge_all()
            return total_pages, list(issues)

    @classmethod
    def get_by_id(cls, id: str) -> Optional[Issue]:
        statement = select(Issue).where(Issue.id == id)

        with rx.session() as session:
            issue = session.exec(statement).one_or_none()

            if issue:
                session.expunge(issue)
            return issue

    @classmethod
    def get_by_id_with_all_relationship(cls, id: str) -> Optional[Issue]:
        statement = (
            select(Issue)
            .options(
                joinedload(Issue.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products).options(
                            joinedload(Product.product_catalog),
                            joinedload(Product.owner),
                            joinedload(Product.storage),
                        ),
                    ),
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.incoming_owner),
                    joinedload(Movement.destination_owner),
                    joinedload(Movement.destination_storage),
                ),
                joinedload(Issue.recipient),
            )
            .where(Issue.id == id)
        )

        with rx.session() as session:
            issue = session.exec(statement).one_or_none()

            if issue:
                session.expunge(issue)
            return issue

    @classmethod
    def get_by_id_with_movement_product_storage_owner_recipient(
        cls, id: str
    ) -> Optional[Issue]:
        statement = (
            select(Issue)
            .options(
                joinedload(Issue.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products),
                    ),
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.incoming_owner),
                    joinedload(Movement.destination_storage),
                ),
                joinedload(Issue.recipient),
            )
            .where(Issue.id == id)
        )

        with rx.session() as session:
            issue = session.exec(statement).one_or_none()

            if issue:
                session.expunge(issue)
            return issue

    @classmethod
    def add_one(cls, issue: Issue, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                session.add(issue)
                session.flush()

                position_lines = diff_position_lines(
                    None, issue.movement.products_catalog, session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title, label=movement_position_label,
                )
                record_action(
                    session, actor_login, issue.id,
                    IssueCreated.for_create(movement_view(issue), session, lines=position_lines),
                )

                session.commit()
                return True, "Выдача успешно добавлена", issue.id

        except IntegrityError as e:
            return False, "Ошибка: Выдача не может быть добавлена", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1

    @classmethod
    def edit_one(cls, issue: Issue, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                old_issue = session.get(Issue, issue.id)
                if old_issue is None:
                    return False, "Ошибка: Выдача не найдена", -1
                old_snapshot = IssueUpdated.snapshot(movement_view(old_issue))

                merged = session.merge(issue)

                record_action(
                    session, actor_login, merged.id,
                    IssueUpdated.from_diff(old_snapshot, movement_view(merged), session),
                )

                session.commit()
                return True, "Выдача успешно изменена", issue.id

        except IntegrityError as e:
            return False, "Ошибка: Выдача не может быть изменена", -1
        except SQLAlchemyError as e:
            return False, f"Ошибка: {str(e)}", -1


class ClientIssueDAO:
    @classmethod
    def get_all(cls) -> List[ClientIssue]:
        statement = select(ClientIssue)

        with rx.session() as session:
            client_issues = session.exec(statement).all()

            if len(client_issues) > 0:
                session.expunge_all()
            return list(client_issues)

    @classmethod
    def get_all_with_all_relationship(cls) -> List[ClientIssue]:
        statement = select(ClientIssue).options(
            joinedload(ClientIssue.movement).options(
                selectinload(Movement.products_catalog).options(
                    joinedload(MovementProductsCatalog.product),
                    selectinload(MovementProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                        joinedload(Product.owner),
                        joinedload(Product.storage),
                    ),
                ),
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
            ),
            joinedload(ClientIssue.recipient),
        )

        with rx.session() as session:
            client_issues = session.exec(statement).all()

            if len(client_issues) > 0:
                session.expunge_all()
            return list(client_issues)

    @classmethod
    def get_paginated(
        cls,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        incoming_storage: Optional[str] = None,
        destination_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        recipient: Optional[str] = None,
        contract_number: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> tuple[int, List[ClientIssue]]:
        conditions = movement_filter_conditions(
            date_from, date_to, statuses,
            incoming_storage=incoming_storage,
            destination_storage=destination_storage,
            incoming_owner=incoming_owner,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

        client_issue_conditions = []
        if recipient and recipient not in ("", "all"):
            try:
                client_issue_conditions.append(ClientIssue.id_recipient == int(recipient))
            except (TypeError, ValueError):
                pass
        if contract_number and contract_number.strip():
            client_issue_conditions.append(
                func.lower(func.coalesce(ClientIssue.contract_number, "")).like(
                    f"%{contract_number.strip().lower()}%"
                )
            )

        with rx.session() as session:
            count_stmt = select(func.count(ClientIssue.id)).where(ClientIssue.id.in_(movement_ids))
            for cond in client_issue_conditions:
                count_stmt = count_stmt.where(cond)
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

            statement = (
                select(ClientIssue)
                .join(Movement, ClientIssue.id == Movement.id)
                .outerjoin(Storage, Movement.id_destination_storage == Storage.id)
                .outerjoin(Worker, ClientIssue.id_recipient == Worker.id)
                .options(
                    joinedload(ClientIssue.movement).options(
                        joinedload(Movement.incoming_storage),
                        joinedload(Movement.incoming_owner),
                        joinedload(Movement.destination_storage),
                    ),
                    joinedload(ClientIssue.recipient),
                )
                .where(ClientIssue.id.in_(movement_ids))
            )
            for cond in client_issue_conditions:
                statement = statement.where(cond)

            sort_map = {
                "id": ClientIssue.id,
                "date": Movement.date,
                "destination_storage": func.lower(func.coalesce(Storage.title, "")),
                "contract_number": func.lower(func.coalesce(ClientIssue.contract_number, "")),
                "recipient": func.lower(func.coalesce(Worker.fio, "")),
                "status": Movement.status,
            }
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=ClientIssue.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)
            client_issues = session.exec(statement).all()
            if len(client_issues) > 0:
                session.expunge_all()
            return total_pages, list(client_issues)

    @classmethod
    def get_by_id(cls, id: str) -> Optional[ClientIssue]:
        statement = select(ClientIssue).where(ClientIssue.id == id)

        with rx.session() as session:
            client_issue = session.exec(statement).one_or_none()

            if client_issue:
                session.expunge(client_issue)
            return client_issue

    @classmethod
    def get_by_id_with_all_relationship(cls, id: str) -> Optional[ClientIssue]:
        statement = (
            select(ClientIssue)
            .options(
                joinedload(ClientIssue.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products).options(
                            joinedload(Product.product_catalog),
                            joinedload(Product.owner),
                            joinedload(Product.storage),
                        ),
                    ),
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.incoming_owner),
                    joinedload(Movement.destination_owner),
                    joinedload(Movement.destination_storage),
                ),
                joinedload(ClientIssue.recipient),
            )
            .where(ClientIssue.id == id)
        )

        with rx.session() as session:
            client_issue = session.exec(statement).one_or_none()

            if client_issue:
                session.expunge(client_issue)
            return client_issue

    @classmethod
    def get_by_id_with_movement_product_storage_owner_recipient(
        cls, id: str
    ) -> Optional[ClientIssue]:
        statement = (
            select(ClientIssue)
            .options(
                joinedload(ClientIssue.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products),
                    ),
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.incoming_owner),
                    joinedload(Movement.destination_storage),
                ),
                joinedload(ClientIssue.recipient),
            )
            .where(ClientIssue.id == id)
        )

        with rx.session() as session:
            client_issue = session.exec(statement).one_or_none()

            if client_issue:
                session.expunge(client_issue)
            return client_issue

    @classmethod
    def add_one(cls, client_issue: ClientIssue, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                session.add(client_issue)
                session.flush()

                position_lines = diff_position_lines(
                    None, client_issue.movement.products_catalog, session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title, label=movement_position_label,
                )
                record_action(
                    session, actor_login, client_issue.id,
                    ClientIssueCreated.for_create(movement_view(client_issue), session, lines=position_lines),
                )

                session.commit()
                return True, "Видача клієнту успішно додана", client_issue.id

        except IntegrityError as e:
            return False, "Помилка: видача клієнту не може бути додана", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1

    @classmethod
    def edit_one(cls, client_issue: ClientIssue, actor_login: str) -> tuple[bool, str, int]:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                old_client_issue = session.get(ClientIssue, client_issue.id)
                if old_client_issue is None:
                    return False, "Помилка: видачу клієнту не знайдено", -1
                old_snapshot = ClientIssueUpdated.snapshot(movement_view(old_client_issue))

                merged = session.merge(client_issue)

                record_action(
                    session, actor_login, merged.id,
                    ClientIssueUpdated.from_diff(old_snapshot, movement_view(merged), session),
                )

                session.commit()
                return True, "Видача клієнту успішно змінена", client_issue.id

        except IntegrityError as e:
            return False, "Помилка: видача клієнту не може бути змінена", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1


class SaleDAO:
    @classmethod
    def get_all(cls) -> List[Sale]:
        statement = select(Sale)

        with rx.session() as session:
            sales = session.exec(statement).all()

            if len(sales) > 0:
                session.expunge_all()
            return list(sales)

    @classmethod
    def get_all_with_all_relationship(cls) -> List[Sale]:
        statement = select(Sale).options(
            joinedload(Sale.movement).options(
                selectinload(Movement.products_catalog).options(
                    joinedload(MovementProductsCatalog.product),
                    selectinload(MovementProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                    ),
                ),
                joinedload(Movement.incoming_storage),
                joinedload(Movement.incoming_owner),
            ),
            joinedload(Sale.responsible),
        )

        with rx.session() as session:
            sales = session.exec(statement).all()

            if len(sales) > 0:
                session.expunge_all()
            return list(sales)

    @classmethod
    def get_paginated(
        cls,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        incoming_storage: Optional[str] = None,
        incoming_owner: Optional[str] = None,
        responsible: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> tuple[int, List[Sale]]:
        conditions = movement_filter_conditions(
            date_from, date_to, statuses,
            incoming_storage=incoming_storage,
            incoming_owner=incoming_owner,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

        # Фільтр за відповідальним — на таблиці Sale.
        sale_conditions = []
        if responsible and responsible not in ("", "all"):
            try:
                sale_conditions.append(Sale.id_responsible == int(responsible))
            except (TypeError, ValueError):
                pass

        with rx.session() as session:
            count_stmt = select(func.count(Sale.id)).where(Sale.id.in_(movement_ids))
            for cond in sale_conditions:
                count_stmt = count_stmt.where(cond)
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

            statement = (
                select(Sale)
                .join(Movement, Sale.id == Movement.id)
                .outerjoin(Storage, Movement.id_incoming_storage == Storage.id)
                .outerjoin(Worker, Sale.id_responsible == Worker.id)
                .options(
                    joinedload(Sale.movement).options(
                        joinedload(Movement.incoming_storage),
                        joinedload(Movement.incoming_owner),
                    ),
                    joinedload(Sale.responsible),
                )
                .where(Sale.id.in_(movement_ids))
            )
            for cond in sale_conditions:
                statement = statement.where(cond)

            sort_map = {
                "id": Sale.id,
                "date": Movement.date,
                "incoming_storage": func.lower(func.coalesce(Storage.title, "")),
                "responsible": func.lower(func.coalesce(Worker.fio, "")),
                "total_cost": func.coalesce(Movement.total_cost, 0.0),
                "status": Movement.status,
            }
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=Sale.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)
            sales = session.exec(statement).all()
            if len(sales) > 0:
                session.expunge_all()
            return total_pages, list(sales)

    @classmethod
    def get_by_id(cls, id: str) -> Optional[Sale]:
        statement = select(Sale).where(Sale.id == id)

        with rx.session() as session:
            sale = session.exec(statement).one_or_none()

            if sale:
                session.expunge(sale)
            return sale

    @classmethod
    def get_by_id_with_all_relationship(cls, id: str) -> Optional[Sale]:
        statement = (
            select(Sale)
            .options(
                joinedload(Sale.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products).options(
                            joinedload(Product.product_catalog),
                        ),
                    ),
                    joinedload(Movement.incoming_storage),
                    joinedload(Movement.incoming_owner),
                ),
                joinedload(Sale.responsible),
            )
            .where(Sale.id == id)
        )

        with rx.session() as session:
            sale = session.exec(statement).one_or_none()

            if sale:
                session.expunge(sale)
            return sale

    @classmethod
    def add_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        """Створює продаж: будує поліморфний Movement (тип SALE), його позиції
        (MovementProductsCatalog з ціною за позицією) і дочірній запис Sale.
        `movement_products_list` — підсумковий перелік одиниць ТМЦ, `prices` —
        ціна за одиницю за ключем id позиції каталогу."""
        try:
            with rx.session() as session:
                prices: Dict[int, float] = form_data.get("prices", {})

                movement: Movement = Movement(
                    type=MovementsType.SALE,
                    id_user=form_data["id_user"],
                    id_incoming_storage=form_data.get("id_incoming_storage"),
                    id_incoming_owner=form_data.get("id_incoming_owner"),
                    date=form_data.get("date"),
                    comment=form_data.get("comment"),
                    status=form_data.get("status"),
                    total_cost=0.0,
                )

                # Групуємо за колонкою id_product_catalog (завжди завантажена),
                # не чіпаючи ліниву зв'язку product_catalog у відокремлених інстансів.
                # Самі ж одиниці ТМЦ перечитуємо в межах поточної сесії за id —
                # інакше зв'язування відокремлених інстансів дає DetachedInstanceError.
                products_list: List[Product] = form_data.get("movement_products_list", [])
                catalog_to_ids: "OrderedDict[int, List[int]]" = OrderedDict()
                for product in products_list:
                    catalog_to_ids.setdefault(product.id_product_catalog, []).append(
                        product.id
                    )

                all_ids = [pid for ids in catalog_to_ids.values() for pid in ids]
                bound_products = {
                    p.id: p
                    for p in session.exec(
                        select(Product).where(Product.id.in_(all_ids))
                    ).all()
                }

                # Подільність/ємність позицій каталогу — для пропорційного
                # розрахунку вартості частини подільного ТМЦ (sale_line_cost).
                catalog_meta = {
                    c.id: (c.divisible, c.capacity)
                    for c in session.exec(
                        select(ProductCatalog).where(
                            ProductCatalog.id.in_(list(catalog_to_ids.keys()))
                        )
                    ).all()
                }

                movement_products_catalog: List[MovementProductsCatalog] = []
                total_cost = 0.0
                for catalog_id, ids in catalog_to_ids.items():
                    price = float(prices.get(catalog_id, 0.0))
                    units = [bound_products[i] for i in ids if i in bound_products]
                    divisible, capacity = catalog_meta.get(catalog_id, (False, 0))
                    line_units = [(u.count or 0, divisible, capacity) for u in units]
                    movement_products_catalog.append(
                        MovementProductsCatalog(
                            id_product_catalog=catalog_id,
                            count=len(units),
                            price=price,
                            products=units,
                        )
                    )
                    total_cost += sale_line_cost(price, line_units)

                movement.products_catalog = movement_products_catalog
                movement.total_cost = total_cost

                sale: Sale = Sale(
                    id_responsible=form_data["id_responsible"],
                    client_info=form_data.get("client_info"),
                    movement=movement,
                )

                session.add(sale)
                session.flush()

                position_lines = diff_position_lines(
                    None, movement.products_catalog, session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title, label=movement_position_label,
                )
                record_action(
                    session, actor_login, sale.id,
                    SaleCreated.for_create(movement_view(sale), session, lines=position_lines),
                )

                session.commit()
                return True, "Продаж успішно додано", sale.id

        except IntegrityError as e:
            return False, "Помилка: Продаж не може бути додано", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1

    @classmethod
    def edit_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        """Редагування продажу: змінюються лише статус і коментар руху
        (склад/власник/позиції продажу не редагуються)."""
        try:
            with rx.session() as session:
                sale = session.get(Sale, form_data["id"])
                if sale is None:
                    return False, "Помилка: Продаж не знайдено", -1

                movement = session.get(Movement, form_data["id"])
                if movement is None:
                    return False, "Помилка: Рух товару не знайдено", -1

                old_snapshot = SaleUpdated.snapshot(movement_view(sale))

                if "status" in form_data:
                    movement.status = form_data["status"]
                if "comment" in form_data:
                    movement.comment = form_data["comment"]
                if "client_info" in form_data:
                    sale.client_info = form_data["client_info"]

                record_action(
                    session, actor_login, sale.id,
                    SaleUpdated.from_diff(old_snapshot, movement_view(sale), session),
                )

                session.commit()
                return True, "Продаж успішно змінено", sale.id

        except IntegrityError as e:
            return False, "Помилка: Продаж не може бути змінено", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1


class SaleReturnDAO:
    """Повернення продажу: проданий ТМЦ (одиниці is_deleted=True) приймається
    назад на склад. Загальна компенсована вартість — Movement.total_cost,
    компенсація за позицію — MovementProductsCatalog.price."""

    @classmethod
    def get_paginated(
        cls,
        page: int = 1,
        limit: int = 20,
        date_from: str = "",
        date_to: str = "",
        statuses: Optional[List[int]] = None,
        destination_storage: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> tuple[int, List[SaleReturn]]:
        conditions = movement_filter_conditions(
            date_from, date_to, statuses,
            destination_storage=destination_storage,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id).where(Movement.type == MovementsType.SALE_RETURN)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

        with rx.session() as session:
            count_stmt = select(func.count(SaleReturn.id)).where(
                SaleReturn.id.in_(movement_ids)
            )
            total = session.exec(count_stmt).one()
            total_pages = max(1, math.ceil(total / limit))
            skip = (max(1, page) - 1) * limit

            statement = (
                select(SaleReturn)
                .join(Movement, SaleReturn.id == Movement.id)
                .outerjoin(Storage, Movement.id_destination_storage == Storage.id)
                .options(
                    joinedload(SaleReturn.movement).options(
                        joinedload(Movement.destination_storage),
                    ),
                )
                .where(SaleReturn.id.in_(movement_ids))
            )

            sort_map = {
                "id": SaleReturn.id,
                "date": Movement.date,
                "id_sale": SaleReturn.id_sale,
                "destination_storage": func.lower(func.coalesce(Storage.title, "")),
                "total_cost": func.coalesce(Movement.total_cost, 0.0),
                "status": Movement.status,
            }
            statement = _apply_order_by(
                statement,
                sort_map,
                sort_specs=sort_specs,
                tie_breaker_col=SaleReturn.id,
                sort_by=sort_by,
                sort_dir=sort_dir,
                default_col="id",
                default_dir="desc",
            ).offset(skip).limit(limit)
            returns = session.exec(statement).all()
            if len(returns) > 0:
                session.expunge_all()
            return total_pages, list(returns)

    @classmethod
    def get_by_id_with_all_relationship(cls, id: int) -> Optional[SaleReturn]:
        statement = (
            select(SaleReturn)
            .options(
                joinedload(SaleReturn.movement).options(
                    selectinload(Movement.products_catalog).options(
                        joinedload(MovementProductsCatalog.product),
                        selectinload(MovementProductsCatalog.products).options(
                            joinedload(Product.product_catalog),
                        ),
                    ),
                    joinedload(Movement.destination_storage),
                ),
                joinedload(SaleReturn.sale).options(
                    joinedload(Sale.movement),
                ),
            )
            .where(SaleReturn.id == id)
        )
        with rx.session() as session:
            sale_return = session.exec(statement).one_or_none()
            if sale_return:
                session.expunge(sale_return)
            return sale_return

    @classmethod
    def get_returnable_sales(cls) -> List[Sale]:
        """Продажі (не скасовані), у яких є хоча б одна ще не повернена одиниця
        (Product.is_deleted == True) — для селектора у формі повернення."""
        sold_sale_ids = (
            select(Movement.id)
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id_movement == Movement.id,
            )
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .join(Product, Product.id == MovementProducts.id_product)
            .where(Movement.type == MovementsType.SALE)
            .where(Movement.status != MovementsStatus.CANCELED)
            .where(Product.is_deleted == True)
        )
        statement = (
            select(Sale)
            .options(joinedload(Sale.movement))
            .where(Sale.id.in_(sold_sale_ids))
            .order_by(Sale.id.desc())
        )
        with rx.session() as session:
            sales = session.exec(statement).all()
            if len(sales) > 0:
                session.expunge_all()
            return list(sales)

    @classmethod
    def get_sale_units(cls, sale_id: int) -> List[Product]:
        """Одиниці продажу, які ще не повернені (актуальний is_deleted == True),
        з підвантаженим product_catalog. Згруповані по позиції каталогу зовні."""
        statement = (
            select(Product)
            .options(joinedload(Product.product_catalog))
            .join(MovementProducts, MovementProducts.id_product == Product.id)
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .where(MovementProductsCatalog.id_movement == sale_id)
            .where(Product.is_deleted == True)
            .order_by(Product.id_product_catalog, Product.id)
        )
        with rx.session() as session:
            products = session.exec(statement).all()
            if len(products) > 0:
                session.expunge_all()
            return list(products)

    @classmethod
    def get_sale_units_for_edit(cls, sale_id: int, movement_id: int) -> List[Product]:
        """Одиниці продажу, доступні при РЕДАГУВАННІ повернення: ще не повернені
        (is_deleted == True) ПЛЮС ті, що вже входять у це саме повернення (вони
        зараз is_deleted == False, але мають лишатися в переліку для вибору)."""
        already_in_movement = (
            select(MovementProducts.id_product)
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .where(MovementProductsCatalog.id_movement == movement_id)
        )
        statement = (
            select(Product)
            .options(joinedload(Product.product_catalog))
            .join(MovementProducts, MovementProducts.id_product == Product.id)
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .where(MovementProductsCatalog.id_movement == sale_id)
            .where(
                or_(
                    Product.is_deleted == True,
                    Product.id.in_(already_in_movement),
                )
            )
            .distinct()
            .order_by(Product.id_product_catalog, Product.id)
        )
        with rx.session() as session:
            products = session.exec(statement).all()
            if len(products) > 0:
                session.expunge_all()
            return list(products)

    @classmethod
    def add_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        """Створює повернення продажу: Movement (тип SALE_RETURN) із позиціями
        (price = компенсація за позицію, total_cost = Σ компенсацій) і дочірній
        SaleReturn. Повернені одиниці відновлюються (undelete) і переміщуються на
        склад призначення; власник кожної одиниці зберігається."""
        try:
            with rx.session() as session:
                # compensations: id позиції каталогу -> компенсація за позицію.
                compensations: Dict[int, float] = form_data.get("compensations", {})
                product_ids: List[int] = form_data.get("product_ids", [])

                bound_products = {
                    p.id: p
                    for p in session.exec(
                        select(Product).where(Product.id.in_(product_ids))
                    ).all()
                }

                catalog_to_ids: "OrderedDict[int, List[int]]" = OrderedDict()
                for pid in product_ids:
                    product = bound_products.get(pid)
                    if product is None:
                        continue
                    catalog_to_ids.setdefault(
                        product.id_product_catalog, []
                    ).append(pid)

                # Останній власник = власник, із яким ТМЦ було продано
                # (`id_incoming_owner` вихідного продажу; усі одиниці продажу
                # фільтрувалися за ним). Призначаємо його руху-поверненню.
                sale_movement = session.get(Movement, form_data["id_sale"])
                last_owner = (
                    sale_movement.id_incoming_owner
                    if sale_movement is not None
                    else None
                )

                movement: Movement = Movement(
                    type=MovementsType.SALE_RETURN,
                    id_user=form_data["id_user"],
                    id_destination_storage=form_data.get("id_destination_storage"),
                    id_incoming_owner=last_owner,
                    id_destination_owner=last_owner,
                    date=form_data.get("date"),
                    comment=form_data.get("comment"),
                    status=form_data.get("status"),
                    total_cost=0.0,
                )

                movement_products_catalog: List[MovementProductsCatalog] = []
                total_cost = 0.0
                for catalog_id, ids in catalog_to_ids.items():
                    compensation = float(compensations.get(catalog_id, 0.0))
                    units = [bound_products[i] for i in ids if i in bound_products]
                    movement_products_catalog.append(
                        MovementProductsCatalog(
                            id_product_catalog=catalog_id,
                            count=len(units),
                            price=compensation,
                            products=units,
                        )
                    )
                    total_cost += compensation

                movement.products_catalog = movement_products_catalog
                movement.total_cost = round(total_cost, 2)

                sale_return: SaleReturn = SaleReturn(
                    id_sale=form_data["id_sale"],
                    movement=movement,
                )

                # Повертаємо одиниці у залишки на склад призначення; власником
                # призначаємо останнього власника (з яким ТМЦ було продано).
                destination_storage = form_data.get("id_destination_storage")
                for pid, product in bound_products.items():
                    product.is_deleted = False
                    if destination_storage is not None:
                        product.id_storage = destination_storage
                    if last_owner is not None:
                        product.id_owner = last_owner
                    session.add(product)

                session.add(sale_return)
                session.flush()

                position_lines = diff_position_lines(
                    None, movement.products_catalog, session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title, label=movement_position_label,
                )
                record_action(
                    session, actor_login, sale_return.id,
                    SaleReturnCreated.for_create(movement_view(sale_return), session, lines=position_lines),
                )

                session.commit()
                return True, "Повернення продажу успішно додано", sale_return.id

        except IntegrityError as e:
            return False, "Помилка: Повернення продажу не може бути додано", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1

    @classmethod
    def edit_one(cls, form_data: dict, actor_login: str) -> tuple[bool, str, int]:
        """Редагування повернення продажу: лише статус і коментар руху."""
        try:
            with rx.session() as session:
                sale_return = session.get(SaleReturn, form_data["id"])
                if sale_return is None:
                    return False, "Помилка: Повернення не знайдено", -1

                movement = session.get(Movement, form_data["id"])
                if movement is None:
                    return False, "Помилка: Рух товару не знайдено", -1

                old_snapshot = SaleReturnUpdated.snapshot(movement_view(sale_return))

                if "status" in form_data:
                    movement.status = form_data["status"]
                if "comment" in form_data:
                    movement.comment = form_data["comment"]

                record_action(
                    session, actor_login, sale_return.id,
                    SaleReturnUpdated.from_diff(old_snapshot, movement_view(sale_return), session),
                )

                session.commit()
                return True, "Повернення продажу успішно змінено", sale_return.id

        except IntegrityError as e:
            return False, "Помилка: Повернення продажу не може бути змінено", -1
        except SQLAlchemyError as e:
            return False, f"Помилка: {str(e)}", -1
