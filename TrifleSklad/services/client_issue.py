import math
from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import func, select

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import ClientIssueCreated, ClientIssueUpdated
from TrifleSklad.audit.labels import (
    diff_position_lines,
    movement_position_label,
    movement_position_title,
    movement_view,
)
from TrifleSklad.dao.movement import movement_filter_conditions
from TrifleSklad.dao.product import ProductDao
from TrifleSklad.models import (
    ClientIssue,
    Movement,
    MovementProductsCatalog,
    Product,
    Storage,
    Worker,
)
from TrifleSklad.services import movement_posting
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.reports._helpers import apply_order_by


class ClientIssueService:
    """Сервіс операції «Видача клієнту» (CLIENT_ISSUE)."""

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
        recipient: Optional[str] = None,
        contract_number: Optional[str] = None,
        catalog_ids: Optional[List[int]] = None,
        sort_by: str = "id",
        sort_dir: str = "desc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
    ) -> Tuple[int, List[ClientIssue]]:
        conditions = movement_filter_conditions(
            date_from,
            date_to,
            statuses,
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
            count_stmt = select(func.count(ClientIssue.id)).where(
                ClientIssue.id.in_(movement_ids)
            )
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
                "contract_number": func.lower(
                    func.coalesce(ClientIssue.contract_number, "")
                ),
                "recipient": func.lower(func.coalesce(Worker.fio, "")),
                "status": Movement.status,
            }
            statement = (
                apply_order_by(
                    statement,
                    sort_map,
                    sort_specs=sort_specs,
                    tie_breaker_col=ClientIssue.id,
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    default_col="id",
                    default_dir="desc",
                )
                .offset(skip)
                .limit(limit)
            )
            client_issues = session.exec(statement).all()
            if client_issues:
                session.expunge_all()
            return total_pages, list(client_issues)

    def get_by_id_with_all_relationship(self, id: int) -> Optional[ClientIssue]:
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
            if client_issue is not None:
                session.expunge(client_issue)
            return client_issue

    def get_by_id_with_movement_product_storage_owner_recipient(
        self, id: int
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
            if client_issue is not None:
                session.expunge(client_issue)
            return client_issue

    def add_one(
        self,
        client_issue: ClientIssue,
        actor_login: str,
        *,
        serials: Optional[Dict[int, str]] = None,
    ) -> ClientIssue:
        try:
            with rx.session() as session:
                session.expire_on_commit = False

                raw_ids = [
                    p.id
                    for mpc in (client_issue.movement.products_catalog or [])
                    for p in (mpc.products or [])
                    if p.id is not None
                ]
                bound_by_id = {
                    p.id: p
                    for p in ProductDao.get_by_ids(session, raw_ids, with_catalog=True)
                }
                for mpc in client_issue.movement.products_catalog or []:
                    mpc.products = [
                        bound_by_id[p.id]
                        for p in (mpc.products or [])
                        if p.id in bound_by_id
                    ]

                session.add(client_issue)
                session.flush()

                if serials:
                    ProductDao.set_serial_numbers(session, serials)
                if bound_by_id:
                    movement_posting.apply(
                        session, client_issue.movement, list(bound_by_id.values())
                    )

                position_lines = diff_position_lines(
                    None,
                    client_issue.movement.products_catalog,
                    session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title,
                    label=movement_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    client_issue.id,
                    ClientIssueCreated.for_create(
                        movement_view(client_issue), session, lines=position_lines
                    ),
                )

                session.commit()
                session.expunge(client_issue)
                return client_issue
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: видача клієнту не може бути додана!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def edit_one(self, client_issue: ClientIssue, actor_login: str) -> ClientIssue:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                old_client_issue = session.get(ClientIssue, client_issue.id)
                if old_client_issue is None:
                    raise ServiceError("Помилка: видачу клієнту не знайдено!")
                old_snapshot = ClientIssueUpdated.snapshot(
                    movement_view(old_client_issue)
                )

                merged = session.merge(client_issue)
                record_action(
                    session,
                    actor_login,
                    merged.id,
                    ClientIssueUpdated.from_diff(
                        old_snapshot, movement_view(merged), session
                    ),
                )

                session.commit()
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: видача клієнту не може бути змінена!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
