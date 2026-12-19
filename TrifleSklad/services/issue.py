import math
from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from sqlmodel import func, select

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import IssueCreated, IssueUpdated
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
from TrifleSklad.declared import RequestStatus
from TrifleSklad.models import (
    Issue,
    Movement,
    MovementProductsCatalog,
    Product,
    Storage,
    Worker,
)
from TrifleSklad.services import movement_posting
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.reports._helpers import apply_order_by


class IssueService:
    """Сервіс операції «Видача» (ISSUE)."""

    def get_paginated(
        self,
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
    ) -> Tuple[int, List[Issue]]:
        conditions = movement_filter_conditions(
            date_from,
            date_to,
            statuses,
            incoming_storage=incoming_storage,
            destination_storage=site,
            incoming_owner=incoming_owner,
            catalog_ids=catalog_ids,
        )
        movement_ids = select(Movement.id)
        for cond in conditions:
            movement_ids = movement_ids.where(cond)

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
            statement = (
                apply_order_by(
                    statement,
                    sort_map,
                    sort_specs=sort_specs,
                    tie_breaker_col=Issue.id,
                    sort_by=sort_by,
                    sort_dir=sort_dir,
                    default_col="id",
                    default_dir="desc",
                )
                .offset(skip)
                .limit(limit)
            )
            issues = session.exec(statement).all()
            if issues:
                session.expunge_all()
            return total_pages, list(issues)

    def get_by_id_with_all_relationship(self, id: int) -> Optional[Issue]:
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
            if issue is not None:
                session.expunge(issue)
            return issue

    def get_by_id_with_movement_product_storage_owner_recipient(
        self, id: int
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
            if issue is not None:
                session.expunge(issue)
            return issue

    def add_one(
        self,
        issue: Issue,
        actor_login: str,
        *,
        serials: Optional[Dict[int, str]] = None,
        request_id: Optional[int] = None,
    ) -> Issue:
        """Атомарно створює видачу, оновлює серійники, застосовує ефект на
        залишки (`movement_posting.apply`), за потреби закриває заявку і пише аудит."""
        try:
            with rx.session() as session:
                session.expire_on_commit = False

                raw_ids = [
                    p.id
                    for mpc in (issue.movement.products_catalog or [])
                    for p in (mpc.products or [])
                    if p.id is not None
                ]
                bound_by_id = {
                    p.id: p
                    for p in ProductDao.get_by_ids(session, raw_ids, with_catalog=True)
                }
                for mpc in issue.movement.products_catalog or []:
                    mpc.products = [
                        bound_by_id[p.id]
                        for p in (mpc.products or [])
                        if p.id in bound_by_id
                    ]

                session.add(issue)
                session.flush()

                if serials:
                    ProductDao.set_serial_numbers(session, serials)
                if bound_by_id:
                    movement_posting.apply(
                        session, issue.movement, list(bound_by_id.values())
                    )

                if request_id is not None:
                    request = RequestDao.get_by_id(request_id, session)
                    if request is not None:
                        req_snapshot = RequestUpdated.snapshot(request)
                        request.status = RequestStatus.COMPLETED
                        request.id_movement = issue.id
                        record_action(
                            session,
                            actor_login,
                            request.id,
                            RequestUpdated.from_diff(req_snapshot, request, session),
                        )

                position_lines = diff_position_lines(
                    None,
                    issue.movement.products_catalog,
                    session,
                    key=lambda x: x.id_product_catalog,
                    title=movement_position_title,
                    label=movement_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    issue.id,
                    IssueCreated.for_create(
                        movement_view(issue), session, lines=position_lines
                    ),
                )

                session.commit()
                session.expunge(issue)
                return issue
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: видачу не може бути додано!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def edit_one(self, issue: Issue, actor_login: str) -> Issue:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                old_issue = session.get(Issue, issue.id)
                if old_issue is None:
                    raise ServiceError("Помилка: видачу не знайдено!")
                old_snapshot = IssueUpdated.snapshot(movement_view(old_issue))

                merged = session.merge(issue)
                record_action(
                    session,
                    actor_login,
                    merged.id,
                    IssueUpdated.from_diff(old_snapshot, movement_view(merged), session),
                )

                session.commit()
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except IntegrityError as e:
            raise ServiceError("Помилка: видачу не може бути змінено!") from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
