import math
from collections import OrderedDict
from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import func, or_, select

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import SaleReturnCreated, SaleReturnUpdated
from TrifleSklad.audit.labels import (
    diff_position_lines,
    movement_position_label,
    movement_position_title,
    movement_view,
)
from TrifleSklad.dao.movement import movement_filter_conditions
from TrifleSklad.dao.product import ProductDao
from TrifleSklad.declared import MovementsType
from TrifleSklad.models import (
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Product,
    Sale,
    SaleReturn,
    Storage,
)
from TrifleSklad.services import movement_posting
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.reports._helpers import apply_order_by


class SaleReturnService:
    """Сервіс операції «Повернення продажу» (SALE_RETURN)."""

    def get_paginated(
        self,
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
    ) -> Tuple[int, List[SaleReturn]]:
        conditions = movement_filter_conditions(
            date_from,
            date_to,
            statuses,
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
            statement = (
                apply_order_by(
                    statement,
                    sort_map,
                    sort_specs=sort_specs,
                    tie_breaker_col=SaleReturn.id,
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    default_col="id",
                    default_dir="desc",
                )
                .offset(skip)
                .limit(limit)
            )
            returns = session.exec(statement).all()
            if returns:
                session.expunge_all()
            return total_pages, list(returns)

    def get_by_id_with_all_relationship(self, id: int) -> Optional[SaleReturn]:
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
            if sale_return is not None:
                session.expunge(sale_return)
            return sale_return

    def get_sale_units(self, sale_id: int) -> List[Product]:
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
            if products:
                session.expunge_all()
            return list(products)

    def get_sale_units_for_edit(self, sale_id: int, movement_id: int) -> List[Product]:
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
            if products:
                session.expunge_all()
            return list(products)

    def add_one(
        self,
        form_data: dict,
        actor_login: str,
        *,
        excluded_flags: Optional[Dict[int, bool]] = None,
    ) -> SaleReturn:
        """Атомарно створює повернення продажу, відновлює одиниці й переносить
        їх на склад призначення (`movement_posting.apply`), виставляє позначки
        обліку та пише аудит."""
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                compensations: Dict[int, float] = form_data.get("compensations", {})
                product_ids: List[int] = form_data.get("product_ids", [])

                bound_products = {
                    p.id: p
                    for p in ProductDao.get_by_ids(session, product_ids, with_catalog=True)
                }

                catalog_to_ids: "OrderedDict[int, List[int]]" = OrderedDict()
                for pid in product_ids:
                    product = bound_products.get(pid)
                    if product is None:
                        continue
                    catalog_to_ids.setdefault(
                        product.id_product_catalog, []
                    ).append(pid)

                sale_movement = session.get(Movement, form_data["id_sale"])
                last_owner = (
                    sale_movement.id_incoming_owner
                    if sale_movement is not None
                    else None
                )

                movement = Movement(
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

                sale_return = SaleReturn(
                    id_sale=form_data["id_sale"],
                    movement=movement,
                )

                session.add(sale_return)
                session.flush()

                if bound_products:
                    movement_posting.apply(
                        session, movement, list(bound_products.values())
                    )
                if excluded_flags:
                    ProductDao.set_excluded_flags(session, excluded_flags)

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
                    sale_return.id,
                    SaleReturnCreated.for_create(
                        movement_view(sale_return), session, lines=position_lines
                    ),
                )

                session.commit()
                session.expunge(sale_return)
                return sale_return
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError(
                "Помилка: повернення продажу не може бути додано!"
            ) from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def edit_one(self, form_data: dict, actor_login: str) -> SaleReturn:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                sale_return = session.get(SaleReturn, form_data["id"])
                if sale_return is None:
                    raise ServiceError("Помилка: повернення не знайдено!")

                movement = session.get(Movement, form_data["id"])
                if movement is None:
                    raise ServiceError("Помилка: рух товару не знайдено!")

                old_snapshot = SaleReturnUpdated.snapshot(movement_view(sale_return))

                if "status" in form_data:
                    movement.status = form_data["status"]
                if "comment" in form_data:
                    movement.comment = form_data["comment"]

                record_action(
                    session,
                    actor_login,
                    sale_return.id,
                    SaleReturnUpdated.from_diff(
                        old_snapshot, movement_view(sale_return), session
                    ),
                )

                session.commit()
                session.expunge(sale_return)
                return sale_return
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError(
                "Помилка: повернення продажу не може бути змінено!"
            ) from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
