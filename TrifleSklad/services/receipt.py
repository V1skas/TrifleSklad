import math
from typing import List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import func, select

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import (
    AdmissionCreated,
    AdmissionDeleted,
    AdmissionUpdated,
    PostingCreated,
    PostingDeleted,
    PostingUpdated,
)
from TrifleSklad.audit.base import LineChange
from TrifleSklad.audit.labels import (
    diff_position_lines,
    diff_unit_lines,
    movement_position_label,
    movement_position_title,
    movement_view,
    snapshot_position_lines,
    snapshot_unit_rows,
)
from TrifleSklad.dao.movement import (
    movement_filter_conditions,
    reconcile_catalog_instances,
)
from TrifleSklad.models import (
    Admission,
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Owner,
    PaymentType,
    Posting,
    Product,
    Storage,
    Supplier,
)
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.reports._helpers import apply_order_by


class _BaseReceiptService:
    """Спільний сервіс для первинних приходів на склад: `Admission` (Постачання)
    та `Posting` (Оприбуткування поза постачанням)."""

    MODEL = Admission
    AUDIT_CREATED = AdmissionCreated
    AUDIT_UPDATED = AdmissionUpdated
    AUDIT_DELETED = AdmissionDeleted
    MSG_ADD_ERR = "Помилка! Постачання не може бути додано."
    MSG_NOT_FOUND = "Помилка! Постачання не знайдено."
    MSG_EDIT_ERR = "Помилка! Постачання не може бути змінено."
    MSG_DELETE_ERR = "Помилка! Постачання не може бути видалено."
    MSG_DELETE_USED = (
        "Помилка! Постачання не може бути видалено, оскільки товари вже використовуються в інших рухах."
    )
    MSG_DUP_INVOICE = "Постачання з таким номером накладної оплати вже існує!"

    @staticmethod
    def normalize_invoice_number(invoice_number: Optional[str]) -> Optional[str]:
        if invoice_number is None:
            return None
        stripped = invoice_number.strip()
        return stripped if stripped else None

    def is_invoice_number_exists(
        self, invoice_number: Optional[str], exclude_id: Optional[int] = None
    ) -> bool:
        normalized = self.normalize_invoice_number(invoice_number)
        if normalized is None:
            return False
        m = self.MODEL
        statement = select(m).where(func.trim(m.invoice_number) == normalized)
        if exclude_id is not None:
            statement = statement.where(m.id != exclude_id)
        with rx.session() as session:
            return session.exec(statement).first() is not None

    def get_paginated(
        self,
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
        m = self.MODEL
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
            statement = (
                apply_order_by(
                    statement,
                    sort_map,
                    sort_specs=sort_specs,
                    tie_breaker_col=m.id,
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    default_col="id",
                    default_dir="desc",
                )
                .offset(skip)
                .limit(limit)
            )
            items = session.exec(statement).all()
            if items:
                session.expunge_all()
            return total_pages, list(items)

    def get_by_id_with_all_relationship(self, id: int):
        m = self.MODEL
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
            if item is not None:
                session.expunge(item)
            return item

    def get_by_id_with_supplier_movement_product_storage_owner(self, id: int):
        m = self.MODEL
        statement = (
            select(m)
            .options(
                joinedload(m.supplier),
                joinedload(m.payment_type),
                joinedload(m.nds_rate),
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
            if item is not None:
                session.expunge(item)
            return item

    def add_one(self, receipt, actor_login: str):
        m = self.MODEL
        try:
            receipt.invoice_number = self.normalize_invoice_number(
                receipt.invoice_number
            )
            reconcile_catalog_instances(receipt.movement)
            with rx.session() as session:
                if receipt.invoice_number is not None:
                    dup_stmt = select(m.id).where(
                        func.trim(m.invoice_number) == receipt.invoice_number
                    )
                    if session.exec(dup_stmt).first() is not None:
                        raise ServiceError(self.MSG_DUP_INVOICE)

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
                    self.AUDIT_CREATED.for_create(
                        movement_view(receipt), session, lines=position_lines
                    ),
                )

                session.commit()
                session.expunge(receipt)
                return receipt
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError(self.MSG_ADD_ERR) from e
        except SQLAlchemyError as e:
            raise ServiceError("Системна помилка!") from e

    @classmethod
    def _delete_line_in_session(
        cls, session, id_movement_products_catalog: int, *, actor_login: Optional[str] = None
    ) -> None:
        mpc: Optional[MovementProductsCatalog] = session.get(
            MovementProductsCatalog, id_movement_products_catalog
        )
        if mpc is None:
            raise ServiceError("Помилка! Позицію не знайдено.")

        products_in_line: List[MovementProducts] = session.exec(
            select(MovementProducts).where(MovementProducts.id_movement_product == mpc.id)
        ).all()
        products: List[Product] = (
            session.exec(
                select(Product).where(Product.id.in_([p.id_product for p in products_in_line]))
            ).all()
            if products_in_line
            else []
        )

        if products:
            other_movements = session.exec(
                select(MovementProducts)
                .where(MovementProducts.id_product.in_([p.id for p in products]))
                .where(MovementProducts.id_movement_product != mpc.id)
            ).all()
            if other_movements:
                raise ServiceError(
                    "Помилка! Позицію не можна видалити, оскільки товар вже використовується в іншому русі."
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

        # Очищуємо M2M-зв'язок через relationship, щоб SQLAlchemy не робив
        # подвійний DELETE з movements_products (SAWarning).
        mpc.products = []
        session.add(mpc)
        session.flush()
        for item in products:
            session.delete(item)
        session.delete(mpc)
        session.flush()

    def edit_one(
        self,
        receipt,
        actor_login: str,
        reason: str = "",
        removed_line_ids: Optional[List[int]] = None,
    ):
        m = self.MODEL
        try:
            receipt.invoice_number = self.normalize_invoice_number(
                receipt.invoice_number
            )
            reconcile_catalog_instances(receipt.movement)
            with rx.session() as session:
                session.expire_on_commit = False
                old_receipt = session.get(m, receipt.id)
                if old_receipt is None:
                    raise ServiceError(self.MSG_NOT_FOUND)
                if receipt.invoice_number is not None:
                    dup_stmt = select(m.id).where(
                        func.trim(m.invoice_number) == receipt.invoice_number,
                        m.id != receipt.id,
                    )
                    if session.exec(dup_stmt).first() is not None:
                        raise ServiceError(self.MSG_DUP_INVOICE)

                old_snapshot = self.AUDIT_UPDATED.snapshot(movement_view(old_receipt))
                old_positions = snapshot_position_lines(
                    old_receipt.movement.products_catalog
                )
                old_units = [
                    product
                    for position in old_receipt.movement.products_catalog
                    for product in position.products
                ]
                old_unit_rows = snapshot_unit_rows(old_units)

                for line_id in removed_line_ids or []:
                    self._delete_line_in_session(session, line_id)

                merged = session.merge(receipt)
                session.flush()

                kept_unit_ids = {
                    product.id
                    for position in merged.movement.products_catalog
                    for product in position.products
                }
                for unit in old_units:
                    if unit.id not in kept_unit_ids:
                        existing_unit = session.get(Product, unit.id)
                        if existing_unit is not None:
                            session.delete(existing_unit)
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
                    self.AUDIT_UPDATED.from_diff(
                        old_snapshot,
                        movement_view(merged),
                        session,
                        reason=reason,
                        lines=position_lines
                        + diff_unit_lines(old_unit_rows, new_unit_rows, session),
                    ),
                )

                session.commit()
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError(self.MSG_EDIT_ERR) from e
        except SQLAlchemyError as e:
            raise ServiceError("Системна помилка!") from e

    def delete_one(self, id: int, actor_login: str, reason: str = "") -> None:
        m = self.MODEL
        try:
            with rx.session() as session:
                receipt = session.get(m, id)
                movement: Optional[Movement] = session.get(Movement, id)
                if receipt is None or movement is None:
                    raise ServiceError(self.MSG_NOT_FOUND)

                movements_products_catalog = session.exec(
                    select(MovementProductsCatalog).where(
                        MovementProductsCatalog.id_movement == id
                    )
                ).all()
                mpc_ids = [mpc.id for mpc in movements_products_catalog]
                products_in_movement = (
                    session.exec(
                        select(MovementProducts).where(
                            MovementProducts.id_movement_product.in_(mpc_ids)
                        )
                    ).all()
                    if mpc_ids
                    else []
                )
                prod_ids = [p.id_product for p in products_in_movement]
                products = (
                    session.exec(select(Product).where(Product.id.in_(prod_ids))).all()
                    if prod_ids
                    else []
                )

                if products:
                    other_movements = session.exec(
                        select(MovementProducts)
                        .where(
                            MovementProducts.id_product.in_([p.id for p in products])
                        )
                        .where(MovementProducts.id_movement_product.not_in(mpc_ids))
                    ).all()
                    if other_movements:
                        raise ServiceError(self.MSG_DELETE_USED)

                deleted_action = self.AUDIT_DELETED.for_delete(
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

                for mpc in movements_products_catalog:
                    mpc.products = []
                    session.add(mpc)
                session.flush()
                for mpc in movements_products_catalog:
                    session.delete(mpc)
                session.delete(receipt)
                session.delete(movement)
                for item in products:
                    session.delete(item)
                session.commit()
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError(self.MSG_DELETE_ERR) from e
        except SQLAlchemyError as e:
            raise ServiceError("Системна помилка!") from e


class AdmissionService(_BaseReceiptService):
    MODEL = Admission
    AUDIT_CREATED = AdmissionCreated
    AUDIT_UPDATED = AdmissionUpdated
    AUDIT_DELETED = AdmissionDeleted


class PostingService(_BaseReceiptService):
    MODEL = Posting
    AUDIT_CREATED = PostingCreated
    AUDIT_UPDATED = PostingUpdated
    AUDIT_DELETED = PostingDeleted
    MSG_ADD_ERR = "Помилка! Оприбуткування не може бути додано."
    MSG_NOT_FOUND = "Помилка! Оприбуткування не знайдено."
    MSG_EDIT_ERR = "Помилка! Оприбуткування не може бути змінено."
    MSG_DELETE_ERR = "Помилка! Оприбуткування не може бути видалено."
    MSG_DELETE_USED = (
        "Помилка! Оприбуткування не може бути видалено, оскільки товари вже використовуються в інших рухах."
    )
    MSG_DUP_INVOICE = "Оприбуткування з таким номером накладної вже існує!"
