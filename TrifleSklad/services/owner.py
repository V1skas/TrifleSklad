from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.owner import OwnerCreated, OwnerDeleted, OwnerUpdated
from TrifleSklad.dao.owner import OwnerDao
from TrifleSklad.declared import StorageType, storage_type_list
from TrifleSklad.models import Owner
from TrifleSklad.services._catalog_helpers import (
    format_reasons_message,
    query_balance_positions,
    unit_remain_text,
)
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    OwnerRow,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.services.errors import ServiceError


class OwnerService:
    def get_list_items(self) -> Sequence[Owner]:
        try:
            with rx.session() as session:
                items = OwnerDao.get_all(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[OwnerService][get_list_items][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[Owner]:
        try:
            with rx.session() as session:
                item = OwnerDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[OwnerService][get_by_id][ERROR] {e}")
            raise

    def get_default_id(self) -> Optional[int]:
        try:
            with rx.session() as session:
                return OwnerDao.get_default_id(session)
        except Exception as e:
            print(f"[OwnerService][get_default_id][ERROR] {e}")
            raise

    def get_page_with_stats(
        self,
        *,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, List[OwnerRow]]:
        try:
            with rx.session() as session:
                total_count, total_pages, items = OwnerDao.get_page(
                    session,
                    search_str=search_str,
                    chip_filter=chip_filter,
                    sort_specs=sort_specs,
                    page=page,
                    limit=limit,
                )
                stats_map = OwnerDao.get_stats_for_owner_ids(session, [o.id for o in items])
                rows: List[OwnerRow] = []
                for o in items:
                    pos_cnt, u_cnt, st_cnt, excl_cnt = stats_map.get(o.id, (0, 0, 0, 0))
                    rows.append(
                        OwnerRow(
                            id=o.id,
                            title=o.title,
                            description=o.description or "",
                            is_default=bool(o.is_default),
                            catalog_positions_count=pos_cnt,
                            units_count=u_cnt,
                            storages_count=st_cnt,
                            excluded_count=excl_cnt,
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[OwnerService][get_page_with_stats][ERROR] {e}")
            raise

    def get_owner_summary_stats(self, owner_id: int) -> Tuple[int, int, int, int]:
        try:
            with rx.session() as session:
                stats_map = OwnerDao.get_stats_for_owner_ids(session, [owner_id])
                return stats_map.get(owner_id, (0, 0, 0, 0))
        except Exception as e:
            print(f"[OwnerService][get_owner_summary_stats][ERROR] {e}")
            raise

    def get_owner_storage_breakdown(
        self,
        owner_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> List[StorageBreakdownRow]:
        try:
            with rx.session() as session:
                raw = OwnerDao.get_owner_storage_breakdown(
                    session,
                    owner_id,
                    storage_types=storage_types,
                    sort_specs=sort_specs,
                )
                result: List[StorageBreakdownRow] = []
                for sid, st_title, st_type, u_cnt, excl_cnt in raw:
                    base_url = (
                        routes.CATALOG_CLIENTS_VIEW_ID
                        if st_type == StorageType.CLIENT
                        else routes.CATALOG_STORAGES_VIEW_ID
                    )
                    result.append(
                        StorageBreakdownRow(
                            storage_id=sid,
                            storage_title=st_title,
                            storage_type=st_type,
                            storage_type_label=storage_type_list.get(st_type, "—"),
                            owner_id=owner_id,
                            owner_title="",
                            total_count_label=str(int(u_cnt or 0)),
                            units_count=int(u_cnt or 0),
                            units_label=str(int(u_cnt or 0)),
                            excluded_count=int(excl_cnt or 0),
                            storage_url=f"{base_url}{sid}",
                        )
                    )
                return result
        except Exception as e:
            print(f"[OwnerService][get_owner_storage_breakdown][ERROR] {e}")
            raise

    def get_owner_units(
        self,
        owner_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        search: str = "",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[UnitDetailRow], bool]:
        try:
            with rx.session() as session:
                units, has_more = OwnerDao.get_owner_units(
                    session,
                    owner_id,
                    storage_types=storage_types,
                    search=search,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
                rows: List[UnitDetailRow] = []
                for u in units:
                    cat = u.product_catalog
                    rows.append(
                        UnitDetailRow(
                            id=u.id,
                            catalog_id=u.id_product_catalog,
                            catalog_title=cat.title if cat is not None else "—",
                            unit=cat.unit if cat is not None else "",
                            serial_number=(u.serial_number or "").strip(),
                            remain_label=unit_remain_text(u, cat),
                            storage_id=u.id_storage,
                            storage_title=u.storage.title if u.storage is not None else "—",
                            owner_id=u.id_owner,
                            owner_title="",
                            excluded_from_accounting=bool(u.excluded_from_accounting),
                            product_url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{u.id_product_catalog}",
                            unit_url=f"{routes.REPORTS_UNITS_VIEW_ID}{u.id}",
                        )
                    )
                return rows, has_more
        except Exception as e:
            print(f"[OwnerService][get_owner_units][ERROR] {e}")
            raise

    def get_owner_positions(
        self,
        owner_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        search: str = "",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[BalancePositionRow], bool]:
        try:
            with rx.session() as session:
                return query_balance_positions(
                    session,
                    owner_id=owner_id,
                    storage_types=storage_types,
                    search=search,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
        except Exception as e:
            print(f"[OwnerService][get_owner_positions][ERROR] {e}")
            raise

    @staticmethod
    def _delete_block_reason(owner_id: int, item: Owner, session) -> str:
        reasons: List[str] = []
        if item.is_default:
            reasons.append("власника обрано за замовчуванням для рухів")
        active_units = OwnerDao.count_active_units(session, owner_id)
        if active_units > 0:
            reasons.append(f"активних одиниць на балансі — {active_units}")
        return format_reasons_message("Неможливо видалити власника", reasons)

    def can_delete(self, owner_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = OwnerDao.get_by_id(owner_id, session)
                if item is None:
                    return False, "Власника не знайдено."
                reason = self._delete_block_reason(owner_id, item, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[OwnerService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: Owner, actor_login: str) -> Owner:
        try:
            with rx.session() as session:
                if OwnerDao.exists_by_title(item.title, session):
                    raise ServiceError("Власник з такою назвою вже існує!")
                if item.is_default:
                    OwnerDao.clear_default(session)
                OwnerDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, OwnerCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[OwnerService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: Owner, actor_login: str) -> Owner:
        try:
            with rx.session() as session:
                if OwnerDao.exists_by_title(item.title, session, exclude_id=item.id):
                    raise ServiceError("Власник з такою назвою вже існує!")
                old_snapshot = OwnerUpdated.snapshot(OwnerDao.get_by_id(item.id, session))
                if item.is_default:
                    OwnerDao.clear_default(session, exclude_id=item.id)
                merged = OwnerDao.edit_one(item, session)
                record_action(session, actor_login, item.id, OwnerUpdated.from_diff(old_snapshot, merged, session))
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[OwnerService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = OwnerDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, item, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                OwnerDao.edit_one(item, session)
                record_action(session, actor_login, id, OwnerDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[OwnerService][delete_one][ERROR] {e}")
            return False
