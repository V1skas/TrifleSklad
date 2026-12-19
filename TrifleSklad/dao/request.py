import math
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import Session, func, select

from TrifleSklad.declared import RequestStatus
from TrifleSklad.models import (
    Product,
    Request,
    RequestProducts,
    RequestProductsCatalog,
    User,
)


class RequestDao:
    @staticmethod
    def get_paginated(
        session: Session,
        *,
        page: int = 1,
        limit: int = 20,
        statuses: Optional[Sequence[int]] = None,
        author_login: Optional[str] = None,
    ) -> Tuple[int, List[Request]]:
        """Сторінкований перелік заявок. `statuses` — фільтр за статусом,
        `author_login` (якщо задано) обмежує вибірку заявками цього автора
        (для користувача без права бачити всі заявки)."""
        conditions = [Request.is_deleted == False]
        if statuses:
            conditions.append(Request.status.in_(statuses))
        if author_login is not None:
            conditions.append(Request.id_author == author_login)

        count_stmt = select(func.count(Request.id))
        for cond in conditions:
            count_stmt = count_stmt.where(cond)

        total = session.exec(count_stmt).one()
        total_pages = max(1, math.ceil(total / limit))
        skip = (max(1, page) - 1) * limit

        statement = select(Request).options(
            joinedload(Request.author).joinedload(User.worker),
            joinedload(Request.responsible),
            joinedload(Request.destination_storage),
        )
        for cond in conditions:
            statement = statement.where(cond)
        statement = statement.order_by(Request.id.desc()).offset(skip).limit(limit)

        requests = session.exec(statement).all()
        return total_pages, list(requests)

    @staticmethod
    def get_open_by_type(type: int, session: Session) -> List[Request]:
        """Невиконані заявки заданого типу (для формування руху на їх основі):
        статус «Нова», не видалені, ще не зв'язані з рухом."""
        statement = (
            select(Request)
            .options(
                joinedload(Request.responsible),
                joinedload(Request.destination_storage),
                selectinload(Request.products_catalog).options(
                    joinedload(RequestProductsCatalog.product),
                    selectinload(RequestProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                        joinedload(Product.storage),
                        joinedload(Product.owner),
                    ),
                ),
            )
            .where(Request.is_deleted == False)
            .where(Request.type == type)
            .where(Request.status == RequestStatus.NEW)
            .where(Request.id_movement == None)  # noqa: E711
            .order_by(Request.id.desc())
        )
        return list(session.exec(statement).unique().all())

    @staticmethod
    def get_by_id(id: int, session: Session) -> Optional[Request]:
        return session.get(Request, id)

    @staticmethod
    def get_by_id_with_relationships(id: int, session: Session) -> Optional[Request]:
        statement = (
            select(Request)
            .options(
                joinedload(Request.author).joinedload(User.worker),
                joinedload(Request.responsible),
                joinedload(Request.destination_storage),
                joinedload(Request.movement),
                selectinload(Request.products_catalog).options(
                    joinedload(RequestProductsCatalog.product),
                    selectinload(RequestProductsCatalog.products).options(
                        joinedload(Product.product_catalog),
                        joinedload(Product.storage),
                        joinedload(Product.owner),
                    ),
                ),
            )
            .where(Request.id == id)
            .where(Request.is_deleted == False)
        )
        return session.exec(statement).unique().one_or_none()

    @staticmethod
    def get_id_by_movement(id_movement: int, session: Session) -> Optional[int]:
        return session.exec(
            select(Request.id).where(Request.id_movement == id_movement)
        ).first()

    @staticmethod
    def get_by_movement(id_movement: int, session: Session) -> Optional[Request]:
        return session.exec(
            select(Request).where(Request.id_movement == id_movement)
        ).first()

    @staticmethod
    def get_unit_source_pairs(
        unit_ids: Sequence[int], session: Session
    ) -> set[Tuple[Optional[int], Optional[int]]]:
        unique_ids = sorted(set(unit_ids))
        if len(unique_ids) <= 1:
            return set()
        rows = session.exec(
            select(Product.id_storage, Product.id_owner).where(
                Product.id.in_(unique_ids)
            )
        ).all()
        return {(r[0], r[1]) for r in rows}

    @staticmethod
    def get_positions_with_links(
        request_id: int, session: Session
    ) -> Tuple[List[RequestProductsCatalog], List[RequestProducts]]:
        rows = list(
            session.exec(
                select(RequestProductsCatalog).where(
                    RequestProductsCatalog.id_request == request_id
                )
            ).all()
        )
        rpc_ids = [r.id for r in rows if r.id is not None]
        if not rpc_ids:
            return rows, []
        links = list(
            session.exec(
                select(RequestProducts).where(
                    RequestProducts.id_request_product.in_(rpc_ids)
                )
            ).all()
        )
        return rows, links
