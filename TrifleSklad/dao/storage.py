import math
from typing import Dict, List, Optional, Sequence, Tuple, Union

from sqlalchemy import case, exists, or_
from sqlalchemy.orm import aliased, joinedload, selectinload
from sqlmodel import Session, func, select, update

from TrifleSklad.declared import MovementsStatus, MovementsType, RequestStatus
from TrifleSklad.models import (
    ClientIssue,
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Owner,
    Product,
    ProductCatalog,
    Request,
    Storage,
    Worker,
)
from TrifleSklad.services._catalog_helpers import apply_sort_specs, like_ci, normalize_search


class StorageDao:
    @staticmethod
    def get_all(
        session: Session, with_del: bool = False, type_in: Optional[Sequence[int]] = None
    ) -> Sequence[Storage]:
        """`type_in` — звузити до переліку типів (напр. лише StorageType.CLIENT
        для розділу «Клієнти», або всі типи, крім CLIENT, для «Об'єкти
        підприємства», TS-56)."""
        statement = select(Storage).options(selectinload(Storage.responsible))
        if not with_del:
            statement = statement.where(Storage.is_deleted == False)
        if type_in is not None:
            statement = statement.where(Storage.type.in_(type_in))
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[Storage]:
        statement = select(Storage).options(joinedload(Storage.responsible)).where(Storage.id == id)
        if not with_del:
            statement = statement.where(Storage.is_deleted == False)
        return session.exec(statement).unique().one_or_none()

    @staticmethod
    def get_all_by_type(
        type: int, session: Session, with_del: bool = False
    ) -> Sequence[Storage]:
        return StorageDao.get_all(session, with_del=with_del, type_in=[type])

    @staticmethod
    def is_type(id: int, types: Union[int, Sequence[int]], session: Session) -> bool:
        if isinstance(types, int):
            types = (types,)
        statement = (
            select(Storage.type)
            .where(Storage.id == id)
            .where(Storage.is_deleted == False)
        )
        storage_type = session.exec(statement).one_or_none()
        return storage_type is not None and storage_type in types

    @staticmethod
    def get_default_id(type: int, session: Session) -> Optional[int]:
        statement = (
            select(Storage.id)
            .where(Storage.type == type)
            .where(Storage.is_default == True)
            .where(Storage.is_deleted == False)
        )
        return session.exec(statement).first()

    @staticmethod
    def exists_by_title_type(title: str, type: int, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = (
            select(Storage)
            .where(Storage.title == title)
            .where(Storage.type == type)
            .where(Storage.is_deleted == False)
        )
        if exclude_id is not None:
            statement = statement.where(Storage.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def clear_default(type: int, session: Session, exclude_id: Optional[int] = None) -> None:
        statement = update(Storage).where(Storage.type == type).where(Storage.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(Storage.id != exclude_id)
        session.exec(statement.values(is_default=False))

    @staticmethod
    def _build_filters(
        *,
        type_in: Sequence[int],
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        is_client_section: bool = False,
    ) -> List:
        clauses: List = [
            Storage.is_deleted == False,
            Storage.type.in_(list(type_in)),
        ]
        term = normalize_search(search_str)
        if term:
            search_ors = [
                like_ci(Storage.title, term),
                like_ci(Storage.address, term),
                like_ci(Worker.fio, term),
            ]
            if is_client_section:
                search_ors.append(
                    exists(
                        select(ClientIssue.id)
                        .join(Movement, Movement.id == ClientIssue.id)
                        .where(Movement.id_destination_storage == Storage.id)
                        .where(Movement.status != MovementsStatus.CANCELED)
                        .where(like_ci(ClientIssue.contract_number, term))
                    )
                )
            clauses.append(or_(*search_ors))

        if chip_filter == "warehouse":
            clauses.append(Storage.type == 1)
        elif chip_filter == "site":
            clauses.append(Storage.type == 2)
        elif chip_filter == "department":
            clauses.append(Storage.type == 3)
        elif chip_filter == "default":
            clauses.append(Storage.is_default == True)
        elif chip_filter in ("with_equipment", "has_stock"):
            clauses.append(
                exists(
                    select(Product.id)
                    .where(Product.id_storage == Storage.id)
                    .where(Product.is_deleted == False)
                )
            )
        elif chip_filter == "empty":
            clauses.append(
                ~exists(
                    select(Product.id)
                    .where(Product.id_storage == Storage.id)
                    .where(Product.is_deleted == False)
                )
            )
        return clauses

    @staticmethod
    def get_page(
        session: Session,
        *,
        type_in: Sequence[int],
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        is_client_section: bool = False,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, Sequence[Storage]]:
        clauses = StorageDao._build_filters(
            type_in=type_in,
            search_str=search_str,
            chip_filter=chip_filter,
            is_client_section=is_client_section,
        )
        total_count = int(
            session.exec(
                select(func.count(Storage.id))
                .join(Worker, Worker.id == Storage.id_responsible, isouter=True)
                .where(*clauses)
            ).one()
            or 0
        )
        total_pages = max(math.ceil(total_count / limit), 1)
        safe_page = min(max(page, 1), total_pages)
        skip = (safe_page - 1) * limit

        statement = (
            select(Storage)
            .join(Worker, Worker.id == Storage.id_responsible, isouter=True)
            .options(joinedload(Storage.responsible))
            .where(*clauses)
        )
        col_map = {
            "id": Storage.id,
            "title": func.lower(Storage.title),
            "type": Storage.type,
            "address": func.lower(func.coalesce(Storage.address, "")),
            "responsible": func.lower(func.coalesce(Worker.fio, "")),
        }
        requested_cols = {c for c, _ in (sort_specs or [])}
        if "units_count" in requested_cols:
            col_map["units_count"] = (
                select(func.count(Product.id))
                .where(Product.id_storage == Storage.id)
                .where(Product.is_deleted == False)
                .scalar_subquery()
            )
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(Storage.title).asc(), Storage.id.asc()),
        )
        items = session.exec(statement.offset(skip).limit(limit)).unique().all()
        return total_count, total_pages, items

    @staticmethod
    def get_stats_for_storage_ids(
        session: Session, storage_ids: Sequence[int]
    ) -> Dict[int, Tuple[int, int, int]]:
        """storage_id -> (catalog_positions_count, units_count, excluded_count)."""
        if not storage_ids:
            return {}
        rows = session.exec(
            select(
                Product.id_storage,
                func.count(func.distinct(Product.id_product_catalog)),
                func.count(Product.id),
                func.sum(case((Product.excluded_from_accounting == True, 1), else_=0)),
            )
            .where(Product.id_storage.in_(list(storage_ids)))
            .where(Product.is_deleted == False)
            .group_by(Product.id_storage)
        ).all()
        return {
            int(sid): (int(pos_cnt or 0), int(u_cnt or 0), int(excl_cnt or 0))
            for sid, pos_cnt, u_cnt, excl_cnt in rows
        }

    @staticmethod
    def get_latest_contracts_for_clients(
        session: Session, client_ids: Sequence[int]
    ) -> Dict[int, Tuple[str, str]]:
        """client_id -> (contract_number, installation_address) із останньої нескасованої видачі."""
        if not client_ids:
            return {}
        rows = session.exec(
            select(
                Movement.id_destination_storage,
                ClientIssue.contract_number,
                ClientIssue.installation_address,
            )
            .join(ClientIssue, ClientIssue.id == Movement.id)
            .where(Movement.id_destination_storage.in_(list(client_ids)))
            .where(Movement.status != MovementsStatus.CANCELED)
            .order_by(Movement.date.desc(), Movement.id.desc())
        ).all()
        result: Dict[int, Tuple[str, str]] = {}
        for sid, contract, addr in rows:
            if sid is not None and sid not in result:
                result[int(sid)] = (contract or "—", addr or "")
        return result

    @staticmethod
    def get_storage_units(
        session: Session,
        storage_id: int,
        search: Optional[str] = None,
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Product], bool]:
        statement = (
            select(Product)
            .join(ProductCatalog, ProductCatalog.id == Product.id_product_catalog)
            .join(Owner, Owner.id == Product.id_owner)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.owner),
                joinedload(Product.storage),
            )
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
        )
        term = normalize_search(search)
        if term:
            statement = statement.where(
                or_(
                    like_ci(ProductCatalog.title, term),
                    like_ci(Product.serial_number, term),
                    like_ci(Owner.title, term),
                )
            )
        col_map = {
            "id": Product.id,
            "title": func.lower(ProductCatalog.title),
            "serial_number": func.lower(func.coalesce(Product.serial_number, "")),
            "count": Product.count,
            "owner": func.lower(Owner.title),
            "excluded": Product.excluded_from_accounting,
        }
        requested = {c for c, _ in (sort_specs or [])}
        if "contract_number" in requested:
            contract_subq = (
                select(ClientIssue.contract_number)
                .join(Movement, Movement.id == ClientIssue.id)
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id_movement == Movement.id,
                )
                .join(
                    MovementProducts,
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                )
                .where(MovementProducts.id_product == Product.id)
                .where(Movement.id_destination_storage == storage_id)
                .where(Movement.type == MovementsType.CLIENT_ISSUE)
                .where(Movement.status != MovementsStatus.CANCELED)
                .order_by(Movement.date.desc(), Movement.id.desc())
                .limit(1)
                .scalar_subquery()
            )
            col_map["contract_number"] = func.lower(func.coalesce(contract_subq, ""))
        if "installation_address" in requested:
            addr_subq = (
                select(ClientIssue.installation_address)
                .join(Movement, Movement.id == ClientIssue.id)
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id_movement == Movement.id,
                )
                .join(
                    MovementProducts,
                    MovementProducts.id_movement_product == MovementProductsCatalog.id,
                )
                .where(MovementProducts.id_product == Product.id)
                .where(Movement.id_destination_storage == storage_id)
                .where(Movement.type == MovementsType.CLIENT_ISSUE)
                .where(Movement.status != MovementsStatus.CANCELED)
                .order_by(Movement.date.desc(), Movement.id.desc())
                .limit(1)
                .scalar_subquery()
            )
            col_map["installation_address"] = func.lower(func.coalesce(addr_subq, ""))

        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(ProductCatalog.title).asc(), Product.id.desc()),
        )
        rows = list(session.exec(statement.offset(offset).limit(limit + 1)).unique().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more

    @staticmethod
    def get_latest_client_issue_by_products(
        session: Session, client_id: int, product_ids: Sequence[int]
    ) -> Dict[int, Tuple[int, str, str, str]]:
        """product_id -> (movement_id, date, contract_number, installation_address)."""
        if not product_ids:
            return {}
        rows = session.exec(
            select(
                MovementProducts.id_product,
                Movement.id,
                Movement.date,
                ClientIssue.contract_number,
                ClientIssue.installation_address,
            )
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            .join(ClientIssue, ClientIssue.id == Movement.id)
            .where(MovementProducts.id_product.in_(list(product_ids)))
            .where(Movement.id_destination_storage == client_id)
            .where(Movement.type == MovementsType.CLIENT_ISSUE)
            .where(Movement.status != MovementsStatus.CANCELED)
            .order_by(Movement.date.desc(), Movement.id.desc())
        ).all()
        result: Dict[int, Tuple[int, str, str, str]] = {}
        for pid, mid, mdate, contract, addr in rows:
            if pid not in result:
                result[int(pid)] = (int(mid), str(mdate or ""), contract or "—", addr or "—")
        return result

    @staticmethod
    def get_storage_movements_page(
        session: Session,
        storage_id: int,
        *,
        only_client_issues: bool = False,
        movement_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Movement], bool]:
        src_st = aliased(Storage)
        dst_st = aliased(Storage)
        statement = (
            select(Movement)
            .outerjoin(src_st, src_st.id == Movement.id_incoming_storage)
            .outerjoin(dst_st, dst_st.id == Movement.id_destination_storage)
            .options(
                joinedload(Movement.incoming_storage),
                joinedload(Movement.destination_storage),
                joinedload(Movement.incoming_owner),
                joinedload(Movement.destination_owner),
            )
            .where(
                or_(
                    Movement.id_incoming_storage == storage_id,
                    Movement.id_destination_storage == storage_id,
                )
            )
        )
        if only_client_issues:
            statement = statement.where(
                Movement.type.in_([MovementsType.CLIENT_ISSUE, MovementsType.RETURN])
            )
        if movement_types:
            statement = statement.where(Movement.type.in_(list(movement_types)))
        col_map = {
            "id": Movement.id,
            "type": Movement.type,
            "date": Movement.date,
            "route": (
                func.lower(func.coalesce(src_st.title, "")),
                func.lower(func.coalesce(dst_st.title, "")),
            ),
            "status": Movement.status,
        }
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (Movement.date.desc(), Movement.id.desc()),
        )
        rows = list(session.exec(statement.offset(offset).limit(limit + 1)).unique().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more

    @staticmethod
    def get_storage_movements(
        session: Session,
        storage_id: int,
        *,
        only_client_issues: bool = False,
        limit: int = 20,
    ) -> List[Movement]:
        rows, _ = StorageDao.get_storage_movements_page(
            session, storage_id, only_client_issues=only_client_issues, limit=limit, offset=0
        )
        return rows

    @staticmethod
    def count_active_units(session: Session, storage_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Product.id))
                .where(Product.id_storage == storage_id)
                .where(Product.is_deleted == False)
            ).one()
            or 0
        )

    @staticmethod
    def count_open_requests(session: Session, storage_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Request.id))
                .where(Request.id_destination_storage == storage_id)
                .where(Request.is_deleted == False)
                .where(Request.status == RequestStatus.NEW)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: Storage, session: Session) -> Storage:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: Storage, session: Session) -> Storage:
        return session.merge(item)
