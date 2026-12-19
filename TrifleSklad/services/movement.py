from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import movement_actions_for
from TrifleSklad.audit.actions.request import RequestUpdated
from TrifleSklad.audit.labels import (
    diff_position_lines,
    movement_position_label,
    movement_position_title,
)
from TrifleSklad.dao.movement import MovementDao
from TrifleSklad.dao.product import ProductDao
from TrifleSklad.dao.request import RequestDao
from TrifleSklad.declared import MovementsStatus, RequestStatus
from TrifleSklad.models import Movement, MovementProductsCatalog, Product
from TrifleSklad.services import movement_posting
from TrifleSklad.services.errors import ServiceError


class MovementService:
    """Сервіс базових операцій руху ТМЦ (MOVEMENT, WRITE_OFF, RETURN + спільна
    відміна будь-якого руху через `movement_posting.revert`)."""

    def get_by_type_paginated(
        self,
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
        with rx.session() as session:
            total_pages, movements = MovementDao.get_by_type_paginated(
                session,
                type=type,
                page=page,
                limit=limit,
                date_from=date_from,
                date_to=date_to,
                statuses=statuses,
                incoming_storage=incoming_storage,
                destination_storage=destination_storage,
                incoming_owner=incoming_owner,
                destination_owner=destination_owner,
                catalog_ids=catalog_ids,
                sort_by=sort_by,
                sort_dir=sort_dir,
                sort_specs=sort_specs,
            )
            if movements:
                session.expunge_all()
            return total_pages, movements

    def get_by_id_with_product_storage_owner(self, id: int) -> Optional[Movement]:
        with rx.session() as session:
            movement = MovementDao.get_by_id_with_product_storage_owner(session, id)
            if movement is not None:
                session.expunge_all()
            return movement

    def get_with_products_from_id(
        self, product_ids: List[int], from_movement_id: int
    ) -> List[Movement]:
        if not product_ids:
            return []
        with rx.session() as session:
            movements = MovementDao.get_movements_with_units(
                session, product_ids, after_id=from_movement_id
            )
            if movements:
                session.expunge_all()
            return movements

    def get_history_by_product_id(self, product_id: int) -> List[Movement]:
        with rx.session() as session:
            movements = MovementDao.get_history_by_product_id(session, product_id)
            if movements:
                session.expunge_all()
            return movements

    def add_one(
        self,
        form_data: dict,
        actor_login: str,
        *,
        serials: Optional[Dict[int, str]] = None,
        excluded_flags: Optional[Dict[int, bool]] = None,
    ) -> Movement:
        """Атомарно створює рух (MOVEMENT/WRITE_OFF/RETURN), оновлює серійні
        номери/позначки обліку, застосовує ефект на залишки через
        `movement_posting.apply` та записує аудит."""
        try:
            with rx.session() as session:
                session.expire_on_commit = False

                movement = Movement(
                    id_incoming_owner=form_data.get("id_incoming_owner"),
                    id_incoming_storage=form_data.get("id_incoming_storage"),
                    id_destination_owner=form_data.get("id_destination_owner"),
                    id_destination_storage=form_data.get("id_destination_storage"),
                    type=form_data.get("type"),
                    date=form_data.get("date"),
                    comment=form_data.get("comment"),
                    status=form_data.get("status"),
                    total_cost=0.0,
                    id_user=form_data["id_user"],
                )

                raw_products: List[Product] = form_data.get("movement_products_list") or []
                product_ids = [p.id for p in raw_products if p.id is not None]
                bound_list = list(
                    ProductDao.get_by_ids(session, product_ids, with_catalog=True)
                )
                bound_by_id = {p.id: p for p in bound_list}
                ordered_units = [
                    bound_by_id[p.id] for p in raw_products if p.id in bound_by_id
                ]

                grouped: "OrderedDict[int, List[Product]]" = OrderedDict()
                for unit in ordered_units:
                    grouped.setdefault(unit.id_product_catalog, []).append(unit)

                movement.products_catalog = [
                    MovementProductsCatalog(
                        id_product_catalog=catalog_id,
                        count=len(units),
                        products=units,
                    )
                    for catalog_id, units in grouped.items()
                ]

                session.add(movement)
                session.flush()

                if serials:
                    ProductDao.set_serial_numbers(session, serials)
                if excluded_flags:
                    ProductDao.set_excluded_flags(session, excluded_flags)
                if ordered_units:
                    movement_posting.apply(session, movement, ordered_units)

                Created, _, _ = movement_actions_for(movement.type)
                position_lines = diff_position_lines(
                    None,
                    movement.products_catalog,
                    session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title,
                    label=movement_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    movement.id,
                    Created.for_create(movement, session, lines=position_lines),
                )

                session.commit()
                session.expunge(movement)
                return movement
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: рух товару не може бути додано!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def edit_one(self, form_data: dict, actor_login: str) -> Movement:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                movement = session.get(Movement, form_data["id"])
                if movement is None:
                    raise ServiceError("Помилка: рух товару не знайдено!")

                _, Updated, _ = movement_actions_for(movement.type)
                old_snapshot = Updated.snapshot(movement)

                for key, value in form_data.items():
                    setattr(movement, key, value)

                record_action(
                    session,
                    actor_login,
                    movement.id,
                    Updated.from_diff(old_snapshot, movement, session),
                )

                session.commit()
                session.expunge(movement)
                return movement
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: рух товару не може бути змінено!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def cancel_movement(
        self,
        id: int,
        actor_login: str,
        reason: str = "",
        *,
        revert_stock: bool = True,
        revert_request: bool = False,
    ) -> None:
        """Атомарно відміняє рух: відкочує залишки через
        `movement_posting.revert`, ставить статус CANCELED, за потреби повертає
        пов'язану заявку у стан NEW і записує аудит."""
        try:
            with rx.session() as session:
                movement = session.get(Movement, id)
                if movement is None:
                    raise ServiceError("Помилка: рух товару не знайдено!")

                if revert_stock:
                    unit_ids = MovementDao.get_unit_ids(session, id)
                    if unit_ids:
                        movement_posting.revert(session, movement, unit_ids)

                _, Updated, _ = movement_actions_for(movement.type)
                old_snapshot = Updated.snapshot(movement)
                movement.status = MovementsStatus.CANCELED
                record_action(
                    session,
                    actor_login,
                    movement.id,
                    Updated.from_diff(
                        old_snapshot, movement, session, reason=reason.strip()
                    ),
                )

                if revert_request:
                    request = RequestDao.get_by_movement(id, session)
                    if request is not None:
                        req_snapshot = RequestUpdated.snapshot(request)
                        request.status = RequestStatus.NEW
                        request.id_movement = None
                        record_action(
                            session,
                            actor_login,
                            request.id,
                            RequestUpdated.from_diff(req_snapshot, request, session),
                        )

                session.commit()
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: рух товару не може бути скасовано!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
