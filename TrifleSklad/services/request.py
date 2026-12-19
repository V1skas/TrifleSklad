from typing import Dict, List, Optional, Sequence, Tuple

import reflex as rx
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.request import (
    RequestCreated,
    RequestDeleted,
    RequestUpdated,
    request_position_label,
    request_position_title,
)
from TrifleSklad.audit.labels import diff_position_lines
from TrifleSklad.dao.request import RequestDao
from TrifleSklad.declared import RequestStatus
from TrifleSklad.models import Request, RequestProducts, RequestProductsCatalog
from TrifleSklad.services.errors import ServiceError


class RequestService:
    @staticmethod
    def _validate_concrete_units_single_source(session, all_unit_ids: Sequence[int]) -> None:
        """Перевіряє, що всі конкретні одиниці ТМЦ у заявці належать одному
        складу та одному власнику (оскільки рух формується лише з одного складу
        та одного власника)."""
        pairs = RequestDao.get_unit_source_pairs(all_unit_ids, session)
        if len(pairs) > 1:
            raise ServiceError(
                "Усі конкретні одиниці ТМЦ у заявці мають бути з одного складу та одного власника!"
            )

    def get_paginated(
        self,
        *,
        page: int = 1,
        limit: int = 20,
        statuses: Optional[List[int]] = None,
        author_login: Optional[str] = None,
    ) -> Tuple[int, List[Request]]:
        try:
            with rx.session() as session:
                total_pages, requests = RequestDao.get_paginated(
                    session,
                    page=page,
                    limit=limit,
                    statuses=statuses,
                    author_login=author_login,
                )
                if requests:
                    session.expunge_all()
                return total_pages, requests
        except Exception as e:
            print(f"[RequestService][get_paginated][ERROR] {e}")
            raise

    def get_open_by_type(self, type: int) -> List[Request]:
        try:
            with rx.session() as session:
                requests = RequestDao.get_open_by_type(type, session)
                if requests:
                    session.expunge_all()
                return requests
        except Exception as e:
            print(f"[RequestService][get_open_by_type][ERROR] {e}")
            raise

    def get_by_id_with_relationships(self, id: int) -> Optional[Request]:
        try:
            with rx.session() as session:
                request = RequestDao.get_by_id_with_relationships(id, session)
                if request is not None:
                    session.expunge_all()
                return request
        except Exception as e:
            print(f"[RequestService][get_by_id_with_relationships][ERROR] {e}")
            raise

    def get_id_by_movement(self, id_movement: int) -> Optional[int]:
        try:
            with rx.session() as session:
                return RequestDao.get_id_by_movement(id_movement, session)
        except Exception as e:
            print(f"[RequestService][get_id_by_movement][ERROR] {e}")
            raise

    def add_one(
        self,
        request: Request,
        actor_login: str,
        position_units: Optional[Dict[int, List[int]]] = None,
    ) -> Request:
        try:
            with rx.session() as session:
                session.expire_on_commit = False

                units_by_catalog = position_units or {}
                all_uids = [
                    uid for uids in units_by_catalog.values() for uid in (uids or [])
                ]
                self._validate_concrete_units_single_source(session, all_uids)

                session.add(request)
                session.flush()

                new_positions = []
                for rpc in (request.products_catalog or []):
                    unit_ids = sorted(set(units_by_catalog.get(rpc.id_product_catalog, [])))
                    for uid in unit_ids:
                        session.add(
                            RequestProducts(
                                id_request_product=rpc.id,
                                id_product=uid,
                            )
                        )
                    new_positions.append(
                        (
                            rpc.id_product_catalog,
                            rpc.count,
                            rpc.part_amount,
                            tuple(unit_ids),
                        )
                    )
                session.flush()

                position_lines = diff_position_lines(
                    None,
                    new_positions,
                    session,
                    key=lambda x: x[0],
                    title=request_position_title,
                    label=request_position_label,
                )
                record_action(
                    session,
                    actor_login,
                    request.id,
                    RequestCreated.for_create(request, session, lines=position_lines),
                )

                session.commit()
                session.expunge(request)
                return request
        except ServiceError:
            raise
        except IntegrityError as e:
            print(f"[RequestService][add_one][INTEGRITY_ERROR] {e}")
            raise ServiceError("Помилка! Заявка не може бути створена.") from e
        except SQLAlchemyError as e:
            print(f"[RequestService][add_one][DB_ERROR] {e}")
            raise ServiceError("Системна помилка!") from e

    def edit_one(self, form_data: dict, actor_login: str) -> Request:
        """Редагування заявки (лише невиконаної): тип/отримувач/призначення/
        коментар + перелік позицій. Позиції повністю перестворюються."""
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                request = RequestDao.get_by_id(form_data["id"], session)
                if request is None:
                    raise ServiceError("Помилка: заявку не знайдено")
                if request.status == RequestStatus.COMPLETED:
                    raise ServiceError("Помилка: виконану заявку не можна редагувати")

                old_snapshot = RequestUpdated.snapshot(request)

                for key in (
                    "type",
                    "id_responsible",
                    "id_destination_storage",
                    "comment",
                ):
                    if key in form_data:
                        setattr(request, key, form_data[key])

                position_lines: List = []
                if "positions" in form_data:
                    all_new_uids = [
                        uid
                        for pos in form_data["positions"]
                        if len(pos) > 3 and pos[3]
                        for uid in pos[3]
                    ]
                    self._validate_concrete_units_single_source(session, all_new_uids)

                    old_rows, old_links = RequestDao.get_positions_with_links(
                        request.id, session
                    )
                    old_links_by_rpc: Dict[int, List[int]] = {}
                    for link in old_links:
                        old_links_by_rpc.setdefault(link.id_request_product, []).append(
                            link.id_product
                        )
                        session.delete(link)
                    if old_links:
                        session.flush()

                    old_positions = [
                        (
                            r.id_product_catalog,
                            r.count,
                            r.part_amount,
                            tuple(sorted(old_links_by_rpc.get(r.id, []))),
                        )
                        for r in old_rows
                    ]
                    for old in old_rows:
                        session.delete(old)
                    session.flush()

                    normalized_new_positions = []
                    for pos in form_data["positions"]:
                        catalog_id, count, part = pos[0], pos[1], pos[2]
                        unit_ids = sorted(set(pos[3])) if len(pos) > 3 and pos[3] else []
                        rpc = RequestProductsCatalog(
                            id_request=request.id,
                            id_product_catalog=catalog_id,
                            count=count,
                            part_amount=(part or None),
                        )
                        session.add(rpc)
                        session.flush()
                        for uid in unit_ids:
                            session.add(
                                RequestProducts(
                                    id_request_product=rpc.id,
                                    id_product=uid,
                                )
                            )
                        normalized_new_positions.append(
                            (catalog_id, count, (part or None), tuple(unit_ids))
                        )
                    session.flush()

                    position_lines = diff_position_lines(
                        old_positions,
                        normalized_new_positions,
                        session,
                        key=lambda x: x[0],
                        title=request_position_title,
                        label=request_position_label,
                    )

                record_action(
                    session,
                    actor_login,
                    request.id,
                    RequestUpdated.from_diff(old_snapshot, request, session, lines=position_lines),
                )

                session.commit()
                session.expunge(request)
                return request
        except ServiceError:
            raise
        except IntegrityError as e:
            print(f"[RequestService][edit_one][INTEGRITY_ERROR] {e}")
            raise ServiceError("Помилка! Заявка не може бути змінена.") from e
        except SQLAlchemyError as e:
            print(f"[RequestService][edit_one][DB_ERROR] {e}")
            raise ServiceError("Системна помилка!") from e

    def mark_completed(self, id: int, id_movement: int, actor_login: str) -> Request:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                request = RequestDao.get_by_id(id, session)
                if request is None:
                    raise ServiceError("Помилка: заявку не знайдено")
                old_snapshot = RequestUpdated.snapshot(request)
                request.status = RequestStatus.COMPLETED
                request.id_movement = id_movement
                record_action(
                    session,
                    actor_login,
                    request.id,
                    RequestUpdated.from_diff(old_snapshot, request, session),
                )
                session.commit()
                session.expunge(request)
                return request
        except ServiceError:
            raise
        except SQLAlchemyError as e:
            print(f"[RequestService][mark_completed][DB_ERROR] {e}")
            raise ServiceError("Системна помилка!") from e

    def revert_completion_by_movement(self, id_movement: int, actor_login: str) -> bool:
        """Повертає заявку, сформовану в рух `id_movement`, у стан «Нова»
        (та відв'язує від руху) — викликається при скасуванні цього руху."""
        try:
            with rx.session() as session:
                request = RequestDao.get_by_movement(id_movement, session)
                if request is None:
                    return False
                old_snapshot = RequestUpdated.snapshot(request)
                request.status = RequestStatus.NEW
                request.id_movement = None
                record_action(
                    session,
                    actor_login,
                    request.id,
                    RequestUpdated.from_diff(old_snapshot, request, session),
                )
                session.commit()
                return True
        except SQLAlchemyError as e:
            print(f"[RequestService][revert_completion_by_movement][DB_ERROR] {e}")
            raise ServiceError("Системна помилка!") from e

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                request = RequestDao.get_by_id(id, session)
                if request is None:
                    raise ServiceError("Помилка: заявку не знайдено")
                if request.status == RequestStatus.COMPLETED:
                    raise ServiceError("Помилка: виконану заявку не можна видалити")
                deleted_action = RequestDeleted.for_delete(request, session)
                request.is_deleted = True
                record_action(session, actor_login, id, deleted_action)
                session.commit()
                return True
        except ServiceError:
            raise
        except SQLAlchemyError as e:
            print(f"[RequestService][delete_one][DB_ERROR] {e}")
            raise ServiceError("Системна помилка!") from e
