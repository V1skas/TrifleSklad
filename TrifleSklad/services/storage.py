from typing import List, Optional, Sequence, Tuple, Union

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.storage import StorageCreated, StorageDeleted, StorageUpdated
from TrifleSklad.dao.storage import StorageDao
from TrifleSklad.declared import StorageType, storage_type_list
from TrifleSklad.models import Storage
from TrifleSklad.services._catalog_helpers import (
    build_movement_row,
    format_reasons_message,
    query_balance_positions,
    short_date,
    unit_remain_text,
)
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    CatalogMovementRow,
    ClientDeviceRow,
    ClientRow,
    StorageRow,
    UnitDetailRow,
)
from TrifleSklad.services.errors import ServiceError


class StorageService:
    def get_list_items(self, type_in: Optional[Sequence[int]] = None) -> Sequence[Storage]:
        try:
            with rx.session() as session:
                items = StorageDao.get_all(session, type_in=type_in)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[StorageService][get_list_items][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[Storage]:
        try:
            with rx.session() as session:
                item = StorageDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[StorageService][get_by_id][ERROR] {e}")
            raise

    def get_all_by_type(self, type: int) -> Sequence[Storage]:
        return self.get_list_items(type_in=[type])

    def get_default_id(self, type: int) -> Optional[int]:
        try:
            with rx.session() as session:
                return StorageDao.get_default_id(type, session)
        except Exception as e:
            print(f"[StorageService][get_default_id][ERROR] {e}")
            raise

    def is_type(self, id: int, types: Union[int, Sequence[int]]) -> bool:
        try:
            with rx.session() as session:
                return StorageDao.is_type(id, types, session)
        except Exception as e:
            print(f"[StorageService][is_type][ERROR] {e}")
            raise

    def get_storage_page(
        self,
        *,
        type_in: Sequence[int],
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, List[StorageRow]]:
        """Двофазна вибірка сторінки об'єктів підприємства зі статистикою ТМЦ."""
        try:
            with rx.session() as session:
                total_count, total_pages, items = StorageDao.get_page(
                    session,
                    type_in=type_in,
                    search_str=search_str,
                    chip_filter=chip_filter,
                    is_client_section=False,
                    sort_specs=sort_specs,
                    page=page,
                    limit=limit,
                )
                stats_map = StorageDao.get_stats_for_storage_ids(
                    session, [s.id for s in items]
                )
                rows: List[StorageRow] = []
                for s in items:
                    pos_cnt, units_cnt, excl_cnt = stats_map.get(s.id, (0, 0, 0))
                    rows.append(
                        StorageRow(
                            id=s.id,
                            type=s.type,
                            type_label=storage_type_list.get(s.type, "—"),
                            title=s.title,
                            address=s.address or "",
                            description=s.description or "",
                            responsible_id=s.id_responsible,
                            responsible_fio=s.responsible.fio if s.responsible is not None else "—",
                            is_default=bool(s.is_default),
                            catalog_positions_count=pos_cnt,
                            units_count=units_cnt,
                            excluded_count=excl_cnt,
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[StorageService][get_storage_page][ERROR] {e}")
            raise

    def get_client_page(
        self,
        *,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, List[ClientRow]]:
        """Двофазна вибірка сторінки клієнтів з обладнанням та останнім договором."""
        try:
            with rx.session() as session:
                total_count, total_pages, items = StorageDao.get_page(
                    session,
                    type_in=[StorageType.CLIENT],
                    search_str=search_str,
                    chip_filter=chip_filter,
                    is_client_section=True,
                    sort_specs=sort_specs,
                    page=page,
                    limit=limit,
                )
                ids = [s.id for s in items]
                stats_map = StorageDao.get_stats_for_storage_ids(session, ids)
                contracts_map = StorageDao.get_latest_contracts_for_clients(session, ids)
                rows: List[ClientRow] = []
                for s in items:
                    pos_cnt, units_cnt, excl_cnt = stats_map.get(s.id, (0, 0, 0))
                    contract, install_addr = contracts_map.get(s.id, ("—", ""))
                    rows.append(
                        ClientRow(
                            id=s.id,
                            title=s.title,
                            address=s.address or "",
                            description=s.description or "",
                            responsible_id=s.id_responsible,
                            responsible_fio=s.responsible.fio if s.responsible is not None else "—",
                            is_default=bool(s.is_default),
                            contract_number=contract,
                            installation_address=install_addr,
                            catalog_positions_count=pos_cnt,
                            units_count=units_cnt,
                            excluded_count=excl_cnt,
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[StorageService][get_client_page][ERROR] {e}")
            raise

    def get_storage_summary_stats(self, storage_id: int) -> Tuple[int, int, int]:
        try:
            with rx.session() as session:
                stats_map = StorageDao.get_stats_for_storage_ids(session, [storage_id])
                return stats_map.get(storage_id, (0, 0, 0))
        except Exception as e:
            print(f"[StorageService][get_storage_summary_stats][ERROR] {e}")
            raise

    def get_storage_units(
        self,
        storage_id: int,
        search: str = "",
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[UnitDetailRow], bool]:
        try:
            with rx.session() as session:
                units, has_more = StorageDao.get_storage_units(
                    session,
                    storage_id,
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
                            storage_title="",
                            owner_id=u.id_owner,
                            owner_title=u.owner.title if u.owner is not None else "—",
                            excluded_from_accounting=bool(u.excluded_from_accounting),
                            product_url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{u.id_product_catalog}",
                            unit_url=f"{routes.REPORTS_UNITS_VIEW_ID}{u.id}",
                        )
                    )
                return rows, has_more
        except Exception as e:
            print(f"[StorageService][get_storage_units][ERROR] {e}")
            raise

    def get_client_devices(
        self,
        client_id: int,
        search: str = "",
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ClientDeviceRow], bool]:
        try:
            with rx.session() as session:
                units, has_more = StorageDao.get_storage_units(
                    session,
                    client_id,
                    search=search,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
                issue_map = StorageDao.get_latest_client_issue_by_products(
                    session, client_id, [u.id for u in units]
                )
                rows: List[ClientDeviceRow] = []
                for u in units:
                    cat = u.product_catalog
                    mid, mdate, contract, install_addr = issue_map.get(u.id, (0, "", "—", "—"))
                    rows.append(
                        ClientDeviceRow(
                            id=u.id,
                            catalog_id=u.id_product_catalog,
                            catalog_title=cat.title if cat is not None else "—",
                            unit=cat.unit if cat is not None else "",
                            serial_number=(u.serial_number or "").strip(),
                            remain_label=unit_remain_text(u, cat),
                            owner_title=u.owner.title if u.owner is not None else "—",
                            excluded_from_accounting=bool(u.excluded_from_accounting),
                            contract_number=contract,
                            installation_address=install_addr,
                            issue_date=short_date(mdate) if mdate else "",
                            movement_url=(
                                f"{routes.MOVEMENT_CLIENT_ISSUES_VIEW_ID}{mid}" if mid > 0 else ""
                            ),
                            product_url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{u.id_product_catalog}",
                            unit_url=f"{routes.REPORTS_UNITS_VIEW_ID}{u.id}",
                        )
                    )
                return rows, has_more
        except Exception as e:
            print(f"[StorageService][get_client_devices][ERROR] {e}")
            raise

    def get_storage_positions(
        self,
        storage_id: int,
        search: str = "",
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[BalancePositionRow], bool]:
        try:
            with rx.session() as session:
                return query_balance_positions(
                    session,
                    storage_id=storage_id,
                    search=search,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
        except Exception as e:
            print(f"[StorageService][get_storage_positions][ERROR] {e}")
            raise

    def get_storage_movements_page(
        self,
        storage_id: int,
        *,
        only_client_issues: bool = False,
        movement_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[CatalogMovementRow], bool]:
        try:
            with rx.session() as session:
                items, has_more = StorageDao.get_storage_movements_page(
                    session,
                    storage_id,
                    only_client_issues=only_client_issues,
                    movement_types=movement_types,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
                return [build_movement_row(m) for m in items], has_more
        except Exception as e:
            print(f"[StorageService][get_storage_movements_page][ERROR] {e}")
            raise

    def get_storage_movements(
        self, storage_id: int, *, only_client_issues: bool = False, limit: int = 20
    ) -> List[CatalogMovementRow]:
        rows, _ = self.get_storage_movements_page(
            storage_id, only_client_issues=only_client_issues, limit=limit, offset=0
        )
        return rows

    @staticmethod
    def _delete_block_reason(storage_id: int, item: Storage, session) -> str:
        reasons: List[str] = []
        if item.is_default:
            reasons.append("об'єкт обраний за замовчуванням для рухів")
        active_units = StorageDao.count_active_units(session, storage_id)
        if active_units > 0:
            reasons.append(f"активних одиниць ТМЦ на балансі — {active_units}")
        open_requests = StorageDao.count_open_requests(session, storage_id)
        if open_requests > 0:
            reasons.append(f"відкритих заявок призначення — {open_requests}")
        label = "клієнта" if item.type == StorageType.CLIENT else "об'єкт зберігання"
        return format_reasons_message(f"Неможливо видалити {label}", reasons)

    def can_delete(self, storage_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = StorageDao.get_by_id(storage_id, session)
                if item is None:
                    return False, "Запис не знайдено."
                reason = self._delete_block_reason(storage_id, item, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[StorageService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: Storage, actor_login: str) -> Storage:
        try:
            with rx.session() as session:
                if StorageDao.exists_by_title_type(item.title, item.type, session):
                    raise ServiceError("Місце зберігання з такою назвою та типом вже існує!")
                if item.is_default:
                    StorageDao.clear_default(item.type, session)
                StorageDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, StorageCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[StorageService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: Storage, actor_login: str) -> Storage:
        try:
            with rx.session() as session:
                if StorageDao.exists_by_title_type(item.title, item.type, session, exclude_id=item.id):
                    raise ServiceError("Місце зберігання з такою назвою та типом вже існує!")
                old_snapshot = StorageUpdated.snapshot(StorageDao.get_by_id(item.id, session))
                if item.is_default:
                    StorageDao.clear_default(item.type, session, exclude_id=item.id)
                merged = StorageDao.edit_one(item, session)
                record_action(session, actor_login, item.id, StorageUpdated.from_diff(old_snapshot, merged, session))
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[StorageService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = StorageDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, item, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                StorageDao.edit_one(item, session)
                record_action(session, actor_login, id, StorageDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[StorageService][delete_one][ERROR] {e}")
            return False
