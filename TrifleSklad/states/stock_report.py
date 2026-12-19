from typing import ClassVar, Dict, List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import (
    StorageType,
    format_amount,
    format_transferred_qty,
    measure_unit,
    whole_unit_label,
)
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.reports.stock import StockReportService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin
from TrifleSklad.states.report_dialog_mixin import ReportDialogReturnMixin

ALL = "all"


class StockReportState(LookupMixin, ReportDialogReturnMixin, AppState):
    in_progress: bool = True

    # (catalog_id, title, unit, «Загальна кількість», «Одиниць»); останні дві —
    # уже відформатовані рядки (Одиниць — дробове по ємності + фіз. к-сть).
    rows: List[Tuple[int, str, str, str, str]] = []

    DEFAULT_SORT_SPECS: ClassVar[List[Tuple[str, str]]] = [("title", "asc")]
    sort_specs: List[Tuple[str, str]] = [("title", "asc")]

    @rx.var
    def sort_directions(self) -> Dict[str, str]:
        return {col: direction for col, direction in self.sort_specs}

    @rx.var
    def sort_indices(self) -> Dict[str, int]:
        return {col: i + 1 for i, (col, _) in enumerate(self.sort_specs)}

    @rx.var
    def has_multiple_sorts(self) -> bool:
        return len(self.sort_specs) > 1

    @rx.var
    def sort_by(self) -> str:
        return self.sort_specs[0][0] if self.sort_specs else "title"

    @rx.var
    def sort_dir(self) -> str:
        return self.sort_specs[0][1] if self.sort_specs else "asc"

    list_categories: List[Tuple[str, str]] = []
    list_owners: List[Tuple[str, str]] = []

    filter_catalog: str = ""
    filter_category: str = ""
    filter_storage: str = ""
    filter_owner: str = ""
    filter_accounting: str = ALL
    exclude_warehouse: bool = False
    exclude_site: bool = False
    exclude_department: bool = False
    exclude_client: bool = False

    search_text: str = ""

    is_units_open: bool = False
    selected_title: str = ""
    selected_catalog_id: int = -1
    unit_rows: List[Tuple[str, str, str, str, str, bool]] = []

    # Значення фільтрів і стан діалогу скидаються лише при першому вході в сесії;
    # повернення з детального перегляду одиниці (повторний монтаж сторінки)
    # зберігає відкритий діалог і фільтри.
    _initialized: bool = False

    def _excluded_types(self) -> List[int]:
        excluded: List[int] = []
        if self.exclude_warehouse:
            excluded.append(StorageType.WAREHOUSE)
        if self.exclude_site:
            excluded.append(StorageType.TECHNICAL_SITE)
        if self.exclude_department:
            excluded.append(StorageType.DEPARTMENT)
        if self.exclude_client:
            excluded.append(StorageType.CLIENT)
        return excluded

    def _allowed_storage_types(self) -> List[int]:
        excluded = set(self._excluded_types())
        return [
            t
            for t in (
                StorageType.WAREHOUSE,
                StorageType.TECHNICAL_SITE,
                StorageType.DEPARTMENT,
                StorageType.CLIENT,
            )
            if t not in excluded
        ]

    def _init_lookup_slots(self):
        cat_filters = {"category_id": self.filter_category} if self.filter_category else {}
        self.lookup_init_slot(
            "filter_catalog",
            "product_catalog",
            filters=cat_filters,
            selected_id=self.filter_catalog or LOOKUP_ALL,
            allow_all=True,
        )
        self.lookup_init_slot(
            "filter_storage",
            "storage",
            filters={"type_in": self._allowed_storage_types()},
            selected_id=self.filter_storage or LOOKUP_ALL,
            allow_all=True,
        )

    def on_lookup_selected(self, slot: str, item_id: str):
        val = "" if item_id in ("", LOOKUP_ALL) else item_id
        if slot == "filter_catalog":
            self.filter_catalog = val
            self._reload()
        elif slot == "filter_storage":
            self.filter_storage = val
            self._reload()

    def _load_filter_options(self):
        self.list_categories = ProductCategoryService().get_hierarchy_options()
        self.list_owners = [(str(o.id), o.title) for o in OwnerService().get_list_items()]

    def _sync_catalog_filter(self):
        if self.filter_catalog != "" and self.filter_category != "":
            allowed = {
                str(cid)
                for cid in ProductCategoryService().get_self_and_descendant_ids(int(self.filter_category))
            }
            cat_obj = (
                ProductCatalogService().get_by_id(int(self.filter_catalog))
                if self.filter_catalog.isdigit()
                else None
            )
            cat_str = str(cat_obj.id_category) if cat_obj and cat_obj.id_category else ""
            if cat_obj is None or cat_str not in allowed:
                self.filter_catalog = ""
        if "filter_catalog" in self.lookup_slots:
            cat_filters = {"category_id": self.filter_category} if self.filter_category else {}
            self.lookup_update_filters(
                "filter_catalog",
                cat_filters,
                reset_selection=(self.filter_catalog == ""),
            )

    def _sync_storage_filter(self):
        excluded = self._excluded_types()
        if self.filter_storage != "" and self.filter_storage.isdigit():
            st_obj = StorageService().get_by_id(int(self.filter_storage))
            if st_obj is not None and st_obj.type in excluded:
                self.filter_storage = ""
        if "filter_storage" in self.lookup_slots:
            self.lookup_update_filters(
                "filter_storage",
                {"type_in": self._allowed_storage_types()},
                reset_selection=(self.filter_storage == ""),
            )

    def _reload(self):
        grouped = StockReportService().get_stock_grouped(
            int(self.filter_catalog) if self.filter_catalog else None,
            int(self.filter_storage) if self.filter_storage else None,
            int(self.filter_owner) if self.filter_owner else None,
            self._excluded_types(),
            int(self.filter_category) if self.filter_category else None,
            self.search_text or None,
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
            accounting=self.filter_accounting,
        )
        self.rows = [
            (
                catalog_id,
                title,
                measure_unit(divisible, unit, capacity_unit),
                format_amount(total_count),
                f"{format_transferred_qty(total_count, units_count, divisible, capacity, no_fixed)} {whole_unit_label(unit)}",
            )
            for (
                catalog_id,
                title,
                unit,
                total_count,
                units_count,
                divisible,
                capacity,
                no_fixed,
                capacity_unit,
            ) in grouped
        ]

    @rx.var
    def has_rows(self) -> bool:
        return len(self.rows) > 0

    @rx.var
    def filter_category_value(self) -> str:
        return self.filter_category if self.filter_category != "" else ALL

    @rx.var
    def filter_owner_value(self) -> str:
        return self.filter_owner if self.filter_owner != "" else ALL

    @rx.event
    def toggle_sort(self, column: str):
        specs = list(self.sort_specs)
        default = list(self.DEFAULT_SORT_SPECS)
        if specs == default and (not default or column != default[0][0]):
            self.sort_specs = [(column, "asc")]
        else:
            col_idx = next((i for i, (c, _) in enumerate(specs) if c == column), None)
            if col_idx is None:
                specs.append((column, "asc"))
            else:
                current_dir = specs[col_idx][1]
                if current_dir == "asc":
                    specs[col_idx] = (column, "desc")
                else:
                    specs.pop(col_idx)
            self.sort_specs = specs if specs else list(default)
        self._reload()

    @rx.event
    def open_unit_view(self, unit_id: str):
        self._mark_dialog_return()
        return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.REPORTS_STOCK)
        if guard is not None:
            yield guard
            return

        self.in_progress = True
        self._load_filter_options()

        # Скид фільтрів і діалогу — лише при першому вході в розділ у межах сесії.
        if not self._initialized:
            self._initialized = True
            self.sort_specs = list(self.DEFAULT_SORT_SPECS)
            self.filter_catalog = ""
            self.filter_category = ""
            self.filter_storage = ""
            self.filter_owner = ""
            self.filter_accounting = ALL
            self.exclude_warehouse = False
            self.exclude_site = False
            self.exclude_department = False
            self.exclude_client = False
            self.search_text = ""
            self.is_units_open = False
            self.unit_rows = []
            self.selected_title = ""
            self.selected_catalog_id = -1

        self._init_lookup_slots()
        self._reload()

        # Повернення з детального перегляду одиниці — відновлюємо відкритий діалог
        # (перечитуємо одиниці за збереженою позицією каталогу).
        if self._should_keep_dialog_on_load() and self.is_units_open and self.selected_catalog_id != -1:
            self._load_units(self.selected_catalog_id, self.selected_title)
        else:
            self.set_units_open(False)

        self.in_progress = False

    @rx.event
    def on_change_search_text(self, value: str):
        self.search_text = value
        self._reload()

    @rx.event
    def on_change_category(self, value: str):
        self.filter_category = "" if value == ALL else value
        self._sync_catalog_filter()
        self._reload()

    @rx.event
    def on_change_owner(self, value: str):
        self.filter_owner = "" if value == ALL else value
        self._reload()

    @rx.event
    def on_change_accounting(self, value: str):
        self.filter_accounting = value
        self._reload()

    @rx.event
    def on_change_exclude_warehouse(self, value: bool):
        self.exclude_warehouse = value
        self._sync_storage_filter()
        self._reload()

    @rx.event
    def on_change_exclude_site(self, value: bool):
        self.exclude_site = value
        self._sync_storage_filter()
        self._reload()

    @rx.event
    def on_change_exclude_department(self, value: bool):
        self.exclude_department = value
        self._sync_storage_filter()
        self._reload()

    @rx.event
    def on_change_exclude_client(self, value: bool):
        self.exclude_client = value
        self._sync_storage_filter()
        self._reload()

    @rx.event
    def reset_filters(self):
        self.sort_specs = list(self.DEFAULT_SORT_SPECS)
        self.filter_catalog = ""
        self.filter_category = ""
        self.filter_storage = ""
        self.filter_owner = ""
        self.filter_accounting = ALL
        self.exclude_warehouse = False
        self.exclude_site = False
        self.exclude_department = False
        self.exclude_client = False
        self.search_text = ""
        self._init_lookup_slots()
        self._reload()

    def _load_units(self, catalog_id: int, title: str) -> None:
        self.selected_title = title
        self.selected_catalog_id = catalog_id
        units = StockReportService().get_stock_units(
            catalog_id,
            int(self.filter_storage) if self.filter_storage else None,
            int(self.filter_owner) if self.filter_owner else None,
            self._excluded_types(),
            self.search_text or None,
            accounting=self.filter_accounting,
        )
        rows: List[Tuple[str, str, str, str, str, bool]] = []
        for unit in units:
            divisible = (
                unit.product_catalog.divisible
                if unit.product_catalog is not None
                else False
            )
            serial = unit.serial_number if unit.serial_number else "—"
            storage = unit.storage.title if unit.storage is not None else "—"
            owner = unit.owner.title if unit.owner is not None else "—"
            count = str(unit.count) if divisible else "—"
            rows.append((str(unit.id), serial, storage, owner, count, unit.excluded_from_accounting))
        self.unit_rows = rows

    @rx.event
    def open_units(self, catalog_id: int, title: str):
        self._clear_dialog_return()
        self._load_units(catalog_id, title)
        self.is_units_open = True

    @rx.event
    def set_units_open(self, value: bool):
        self.is_units_open = value
        if not value:
            self._clear_dialog_return()
            self.unit_rows = []
            self.selected_title = ""
            self.selected_catalog_id = -1
