from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.product_catalog import (
    ProductCatalogCreated,
    ProductCatalogDeleted,
    ProductCatalogUpdated,
)
from TrifleSklad.dao.product_catalog import ProductCatalogDao
from TrifleSklad.declared import (
    StorageType,
    format_amount,
    format_transferred_qty,
    measure_unit,
    storage_type_list,
    whole_unit_label,
)
from TrifleSklad.models import ProductCatalog
from TrifleSklad.services._catalog_helpers import (
    build_movement_row,
    format_catalog_kpi_qty,
    format_reasons_message,
    unit_remain_text,
)
from TrifleSklad.services.catalog_dto import (
    CatalogMovementRow,
    CatalogProductRow,
    CatalogUnitRow,
    ProductSummaryStats,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.services.errors import ServiceError


class ProductCatalogService:
    def get_by_id(self, id: int, with_del: bool = False) -> Optional[ProductCatalog]:
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_id(id, session, with_del=with_del)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[ProductCatalogService][get_by_id][ERROR] {e}")
            raise

    def get_by_title_and_unit(self, title: str, unit: str) -> Optional[ProductCatalog]:
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_title_and_unit(title, unit, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[ProductCatalogService][get_by_title_and_unit][ERROR] {e}")
            raise

    def get_all_exclude_ids(self, exclude_ids: Sequence[int]) -> Sequence[ProductCatalog]:
        try:
            with rx.session() as session:
                items = ProductCatalogDao.get_all_exclude_ids(exclude_ids, session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[ProductCatalogService][get_all_exclude_ids][ERROR] {e}")
            raise

    def get_list_units(self) -> List[str]:
        try:
            with rx.session() as session:
                return ProductCatalogDao.get_list_units(session)
        except Exception as e:
            print(f"[ProductCatalogService][get_list_units][ERROR] {e}")
            raise

    def get_page(
        self, page: int, limit: int, search_str: Optional[str], category_id: Optional[str]
    ) -> Tuple[int, Sequence[ProductCatalog]]:
        try:
            with rx.session() as session:
                count = ProductCatalogDao.get_count_with_search(session, search_str, category_id)
                total_pages, items = ProductCatalogDao.get_page(
                    session, page=page, count_items=count, limit=limit, search_str=search_str, category_id=category_id
                )
                session.expunge_all()
                return total_pages, items
        except Exception as e:
            print(f"[ProductCatalogService][get_page][ERROR] {e}")
            raise

    def get_page_with_stats(
        self,
        *,
        page: int,
        limit: int,
        search_str: Optional[str] = None,
        category_id: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> Tuple[int, int, List[CatalogProductRow]]:
        """Двофазний запит сторінки позицій каталогу з агрегатами залишків."""
        try:
            with rx.session() as session:
                total_count = ProductCatalogDao.get_count_with_search(
                    session,
                    search_str=search_str,
                    category_id=category_id,
                    chip_filter=chip_filter,
                )
                total_pages, items = ProductCatalogDao.get_page(
                    session,
                    page=page,
                    count_items=total_count,
                    limit=limit,
                    search_str=search_str,
                    category_id=category_id,
                    chip_filter=chip_filter,
                    sort_specs=sort_specs,
                )
                stats_map = ProductCatalogDao.get_stats_for_catalog_ids(
                    session, [item.id for item in items]
                )
                rows: List[CatalogProductRow] = []
                for item in items:
                    total_stock, units_cnt, storages_cnt, excl_cnt = stats_map.get(
                        item.id, (0.0, 0, 0, 0)
                    )
                    if item.no_fixed_capacity:
                        cap_label = "∞"
                    elif item.divisible:
                        cap_label = format_amount(item.capacity)
                    else:
                        cap_label = "—"

                    unit_str = (item.unit or "").strip()
                    cap_unit_str = (item.capacity_unit or "").strip()
                    stock_unit = measure_unit(bool(item.divisible), unit_str, cap_unit_str)
                    stock_label = f"{format_amount(total_stock)} {stock_unit}".strip()
                    units_label = format_transferred_qty(
                        total_stock,
                        units_cnt,
                        item.divisible,
                        item.capacity,
                        item.no_fixed_capacity,
                    )
                    rows.append(
                        CatalogProductRow(
                            id=item.id,
                            title=item.title,
                            description=item.description or "",
                            category_id=item.id_category,
                            category_title=item.category.title if item.category is not None else "—",
                            unit=unit_str,
                            capacity_unit=cap_unit_str,
                            whole_unit_label=whole_unit_label(unit_str),
                            divisible=bool(item.divisible),
                            uniq=bool(item.uniq),
                            no_fixed_capacity=bool(item.no_fixed_capacity),
                            capacity_label=cap_label,
                            total_stock=total_stock,
                            total_stock_label=stock_label,
                            units_count=units_cnt,
                            units_count_label=units_label,
                            storages_count=storages_cnt,
                            excluded_count=excl_cnt,
                            has_excluded=excl_cnt > 0,
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[ProductCatalogService][get_page_with_stats][ERROR] {e}")
            raise

    def get_units_page_by_branch(
        self,
        *,
        category_id: Optional[str] = None,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, List[CatalogUnitRow]]:
        """Сторінка активних одиниць (режим «Одиниці та SN» усередині каталогу)."""
        try:
            with rx.session() as session:
                total_count, total_pages, items = ProductCatalogDao.get_units_page_by_branch(
                    session,
                    category_id=category_id,
                    search_str=search_str,
                    chip_filter=chip_filter,
                    sort_specs=sort_specs,
                    page=page,
                    limit=limit,
                )
                rows: List[CatalogUnitRow] = []
                for unit in items:
                    cat = unit.product_catalog
                    sn = (unit.serial_number or "").strip()
                    rows.append(
                        CatalogUnitRow(
                            id=unit.id,
                            catalog_id=unit.id_product_catalog,
                            catalog_title=cat.title if cat is not None else "—",
                            unit=cat.unit if cat is not None else "",
                            serial_number=sn or "—",
                            has_serial=bool(sn),
                            uniq=bool(cat.uniq) if cat is not None else False,
                            divisible=bool(cat.divisible) if cat is not None else False,
                            no_fixed_capacity=bool(cat.no_fixed_capacity) if cat is not None else False,
                            remain_label=unit_remain_text(unit, cat),
                            storage_id=unit.id_storage,
                            storage_title=unit.storage.title if unit.storage is not None else "—",
                            owner_id=unit.id_owner,
                            owner_title=unit.owner.title if unit.owner is not None else "—",
                            excluded_from_accounting=bool(unit.excluded_from_accounting),
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[ProductCatalogService][get_units_page_by_branch][ERROR] {e}")
            raise

    def get_catalog_summary_stats(self, catalog_id: int) -> Tuple[str, int, int, int]:
        """Агреговані KPI однієї позиції: (stock_label, units_cnt, storages_cnt, excluded_cnt)."""
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_id(catalog_id, session, with_del=True)
                stats_map = ProductCatalogDao.get_stats_for_catalog_ids(session, [catalog_id])
                total_stock, units_cnt, storages_cnt, excl_cnt = stats_map.get(
                    catalog_id, (0.0, 0, 0, 0)
                )
                unit_str = (item.unit or "").strip() if item is not None else ""
                cap_unit_str = (item.capacity_unit or "").strip() if item is not None else ""
                divisible = bool(item.divisible) if item is not None else False
                stock_unit = measure_unit(divisible, unit_str, cap_unit_str)
                stock_label = f"{format_amount(total_stock)} {stock_unit}".strip()
                return stock_label, units_cnt, storages_cnt, excl_cnt
        except Exception as e:
            print(f"[ProductCatalogService][get_catalog_summary_stats][ERROR] {e}")
            raise

    def get_catalog_kpi_stats(self, catalog_id: int) -> ProductSummaryStats:
        """5 KPI-показників 360°-картки позиції ТМЦ з розбивкою за місцями зберігання."""
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_id(catalog_id, session, with_del=True)
                unit_str = (item.unit or "").strip() if item is not None else ""
                cap_unit_str = (item.capacity_unit or "").strip() if item is not None else ""
                divisible = bool(item.divisible) if item is not None else False
                by_type = {
                    st_type: (total, u_cnt, excl_cnt)
                    for st_type, total, u_cnt, excl_cnt in ProductCatalogDao.get_location_stats(
                        session, catalog_id
                    )
                }

                tot_qty = sum(v[0] for v in by_type.values())
                tot_units = sum(v[1] for v in by_type.values())
                tot_excl = sum(v[2] for v in by_type.values())

                wh_qty, wh_units, _ = by_type.get(StorageType.WAREHOUSE, (0.0, 0, 0))
                site_qty = (
                    by_type.get(StorageType.TECHNICAL_SITE, (0.0, 0, 0))[0]
                    + by_type.get(StorageType.DEPARTMENT, (0.0, 0, 0))[0]
                )
                site_units = (
                    by_type.get(StorageType.TECHNICAL_SITE, (0.0, 0, 0))[1]
                    + by_type.get(StorageType.DEPARTMENT, (0.0, 0, 0))[1]
                )
                cl_qty, cl_units, _ = by_type.get(StorageType.CLIENT, (0.0, 0, 0))

                w_unit = whole_unit_label(unit_str)
                return ProductSummaryStats(
                    total_label=format_catalog_kpi_qty(tot_qty, tot_units, divisible, unit_str, cap_unit_str),
                    warehouse_label=format_catalog_kpi_qty(wh_qty, wh_units, divisible, unit_str, cap_unit_str),
                    sites_label=format_catalog_kpi_qty(site_qty, site_units, divisible, unit_str, cap_unit_str),
                    clients_label=format_catalog_kpi_qty(cl_qty, cl_units, divisible, unit_str, cap_unit_str),
                    excluded_label=f"{tot_excl} {w_unit}",
                    excluded_count=tot_excl,
                )
        except Exception as e:
            print(f"[ProductCatalogService][get_catalog_kpi_stats][ERROR] {e}")
            raise

    def get_storage_breakdown(
        self,
        catalog_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> List[StorageBreakdownRow]:
        try:
            with rx.session() as session:
                catalog = ProductCatalogDao.get_by_id(catalog_id, session, with_del=True)
                raw_rows = ProductCatalogDao.get_storage_breakdown(
                    session,
                    catalog_id,
                    storage_types=storage_types,
                    sort_specs=sort_specs,
                )
                unit_str = (catalog.unit or "").strip() if catalog is not None else ""
                cap_unit_str = (catalog.capacity_unit or "").strip() if catalog is not None else ""
                divisible = bool(catalog.divisible) if catalog is not None else False
                stock_unit = measure_unit(divisible, unit_str, cap_unit_str)
                w_unit = whole_unit_label(unit_str)
                result: List[StorageBreakdownRow] = []
                for sid, st_title, st_type, oid, o_title, total_cnt, units_cnt, excl_cnt in raw_rows:
                    if catalog is not None:
                        u_qty = format_transferred_qty(
                            float(total_cnt or 0.0),
                            int(units_cnt or 0),
                            catalog.divisible,
                            catalog.capacity,
                            catalog.no_fixed_capacity,
                        )
                        u_label = f"{u_qty} {w_unit}"
                    else:
                        u_label = str(int(units_cnt or 0))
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
                            owner_id=oid,
                            owner_title=o_title,
                            total_count_label=f"{format_amount(total_cnt)} {stock_unit}".strip(),
                            units_count=int(units_cnt or 0),
                            units_label=u_label,
                            whole_unit_label=w_unit,
                            excluded_count=int(excl_cnt or 0),
                            storage_url=f"{base_url}{sid}",
                        )
                    )
                return result
        except Exception as e:
            print(f"[ProductCatalogService][get_storage_breakdown][ERROR] {e}")
            raise

    def get_storage_options_for_catalog(
        self,
        catalog_id: int,
        *,
        storage_types: Optional[Sequence[int]] = None,
    ) -> List[Tuple[str, str]]:
        try:
            with rx.session() as session:
                return ProductCatalogDao.get_storage_options_for_catalog(
                    session, catalog_id, storage_types=storage_types
                )
        except Exception as e:
            print(f"[ProductCatalogService][get_storage_options_for_catalog][ERROR] {e}")
            raise

    def get_units_for_catalog(
        self,
        catalog_id: int,
        storage_id: Optional[int] = None,
        *,
        storage_types: Optional[Sequence[int]] = None,
        search: str = "",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[UnitDetailRow], bool]:
        try:
            with rx.session() as session:
                units, has_more = ProductCatalogDao.get_units_for_catalog(
                    session,
                    catalog_id,
                    storage_id=storage_id,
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
                            owner_title=u.owner.title if u.owner is not None else "—",
                            excluded_from_accounting=bool(u.excluded_from_accounting),
                            product_url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{u.id_product_catalog}",
                            unit_url=f"{routes.REPORTS_UNITS_VIEW_ID}{u.id}",
                        )
                    )
                return rows, has_more
        except Exception as e:
            print(f"[ProductCatalogService][get_units_for_catalog][ERROR] {e}")
            raise

    def get_movements_page(
        self,
        catalog_id: int,
        *,
        movement_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[CatalogMovementRow], bool]:
        try:
            with rx.session() as session:
                raw, has_more = ProductCatalogDao.get_movements_page(
                    session,
                    catalog_id,
                    movement_types=movement_types,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
                return [build_movement_row(m, qty_label=f"{cnt} поз.") for m, cnt in raw], has_more
        except Exception as e:
            print(f"[ProductCatalogService][get_movements_page][ERROR] {e}")
            raise

    def get_recent_movements(self, catalog_id: int, limit: int = 20) -> List[CatalogMovementRow]:
        rows, _ = self.get_movements_page(catalog_id, limit=limit, offset=0)
        return rows

    @staticmethod
    def _delete_block_reason(catalog_id: int, session) -> str:
        reasons: List[str] = []
        active_units = ProductCatalogDao.count_active_units(session, catalog_id)
        if active_units > 0:
            reasons.append(f"активних одиниць на балансі — {active_units}")
        open_requests = ProductCatalogDao.count_open_requests(session, catalog_id)
        if open_requests > 0:
            reasons.append(f"відкритих заявок — {open_requests}")
        return format_reasons_message("Неможливо видалити позицію ТМЦ", reasons)

    def can_delete(self, catalog_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_id(catalog_id, session)
                if item is None:
                    return False, "Позицію каталогу не знайдено."
                reason = self._delete_block_reason(catalog_id, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[ProductCatalogService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: ProductCatalog, actor_login: str) -> ProductCatalog:
        try:
            with rx.session() as session:
                if ProductCatalogDao.exists_by_title_unit(item.title, item.unit, session):
                    raise ServiceError("Товар з такою назвою та одиницею виміру вже існує!")
                ProductCatalogDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, ProductCatalogCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCatalogService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: ProductCatalog, actor_login: str) -> ProductCatalog:
        try:
            with rx.session() as session:
                if ProductCatalogDao.exists_by_title_unit(item.title, item.unit, session, exclude_id=item.id):
                    raise ServiceError("Товар з такою назвою та одиницею виміру вже існує!")
                old_snapshot = ProductCatalogUpdated.snapshot(ProductCatalogDao.get_by_id(item.id, session))
                merged = ProductCatalogDao.edit_one(item, session)
                record_action(
                    session, actor_login, item.id, ProductCatalogUpdated.from_diff(old_snapshot, merged, session)
                )
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCatalogService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = ProductCatalogDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                ProductCatalogDao.edit_one(item, session)
                record_action(session, actor_login, id, ProductCatalogDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCatalogService][delete_one][ERROR] {e}")
            return False
