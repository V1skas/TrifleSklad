import math
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import func, select

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import SaleCreated, SaleUpdated
from TrifleSklad.audit.actions.request import RequestUpdated
from TrifleSklad.audit.labels import (
    diff_position_lines,
    movement_position_label,
    movement_position_title,
    movement_view,
)
from TrifleSklad.dao.movement import movement_filter_conditions
from TrifleSklad.dao.product import ProductDao
from TrifleSklad.dao.request import RequestDao
from TrifleSklad.declared import MovementsType, RequestStatus, sale_line_cost
from TrifleSklad.models import (
    Movement,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
    Sale,
    Storage,
    Worker,
)
from TrifleSklad.services import movement_posting
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.reports._helpers import apply_order_by


class SaleService:
    """Сервіс операції «Продаж» (SALE)."""

    def get_paginated(
        self,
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
    ) -> Tuple[int, List[Sale]]:
        conditions = movement_filter_conditions(
            date_from,
            date_to,
            statuses,
            incoming_storage=incoming_storage,
            incoming_owner=incoming_owner,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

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
            statement = (
                apply_order_by(
                    statement,
                    sort_map,
                    sort_specs=sort_specs,
                    tie_breaker_col=Sale.id,
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    default_col="id",
                    default_dir="desc",
                )
                .offset(skip)
                .limit(limit)
            )
            sales = session.exec(statement).all()
            if sales:
                session.expunge_all()
            return total_pages, list(sales)

    def get_by_id_with_all_relationship(self, id: int) -> Optional[Sale]:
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
            if sale is not None:
                session.expunge(sale)
            return sale

    def add_one(
        self,
        form_data: dict,
        actor_login: str,
        *,
        serials: Optional[Dict[int, str]] = None,
        request_id: Optional[int] = None,
    ) -> Sale:
        """Атомарно створює продаж, оновлює серійники, списує продані одиниці
        (`movement_posting.apply`), за потреби закриває заявку і пише аудит."""
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                prices: Dict[int, float] = form_data.get("prices", {})

                movement = Movement(
                    type=MovementsType.SALE,
                    id_user=form_data["id_user"],
                    id_incoming_storage=form_data.get("id_incoming_storage"),
                    id_incoming_owner=form_data.get("id_incoming_owner"),
                    date=form_data.get("date"),
                    comment=form_data.get("comment"),
                    status=form_data.get("status"),
                    total_cost=0.0,
                )

                products_list: List[Product] = form_data.get("movement_products_list", [])
                catalog_to_ids: "OrderedDict[int, List[int]]" = OrderedDict()
                for product in products_list:
                    catalog_to_ids.setdefault(product.id_product_catalog, []).append(
                        product.id
                    )

                all_ids = [pid for ids in catalog_to_ids.values() for pid in ids]
                bound_products = {
                    p.id: p
                    for p in ProductDao.get_by_ids(session, all_ids, with_catalog=True)
                }

                catalog_meta = (
                    {
                        c.id: (c.divisible, c.capacity)
                        for c in session.exec(
                            select(ProductCatalog).where(
                                ProductCatalog.id.in_(list(catalog_to_ids.keys()))
                            )
                        ).all()
                    }
                    if catalog_to_ids
                    else {}
                )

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

                sale = Sale(
                    id_responsible=form_data["id_responsible"],
                    client_info=form_data.get("client_info"),
                    movement=movement,
                )

                session.add(sale)
                session.flush()

                if serials:
                    ProductDao.set_serial_numbers(session, serials)
                if bound_products:
                    movement_posting.apply(
                        session, movement, list(bound_products.values())
                    )

                if request_id is not None:
                    request = RequestDao.get_by_id(request_id, session)
                    if request is not None:
                        req_snapshot = RequestUpdated.snapshot(request)
                        request.status = RequestStatus.COMPLETED
                        request.id_movement = sale.id
                        record_action(
                            session,
                            actor_login,
                            request.id,
                            RequestUpdated.from_diff(req_snapshot, request, session),
                        )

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
                    sale.id,
                    SaleCreated.for_create(
                        movement_view(sale), session, lines=position_lines
                    ),
                )

                session.commit()
                session.expunge(sale)
                return sale
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: продаж не може бути додано!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def edit_one(self, form_data: dict, actor_login: str) -> Sale:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                sale = session.get(Sale, form_data["id"])
                if sale is None:
                    raise ServiceError("Помилка: продаж не знайдено!")

                movement = session.get(Movement, form_data["id"])
                if movement is None:
                    raise ServiceError("Помилка: рух товару не знайдено!")

                old_snapshot = SaleUpdated.snapshot(movement_view(sale))

                if "status" in form_data:
                    movement.status = form_data["status"]
                if "comment" in form_data:
                    movement.comment = form_data["comment"]
                if "client_info" in form_data:
                    sale.client_info = form_data["client_info"]

                record_action(
                    session,
                    actor_login,
                    sale.id,
                    SaleUpdated.from_diff(old_snapshot, movement_view(sale), session),
                )

                session.commit()
                session.expunge(sale)
                return sale
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: продаж не може бути змінено!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
