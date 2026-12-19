from typing import ClassVar, Dict, List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import (
    format_amount,
    measure_unit,
    movements_status_list,
    movements_type_list,
)
from TrifleSklad.models import Product
from TrifleSklad.movement.list_mixin import ALL, SCROLL_TOP_SCRIPT
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.product import ProductService
from TrifleSklad.services.reports.units import UnitsReportService
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin


class ListUnitsReportState(LookupMixin, AppState):
    in_progress: bool = True

    items: List[Product] = []
    search_str: Optional[str] = None
    filter_catalog_id: str = ALL
    filter_accounting: str = ALL

    DEFAULT_SORT_SPECS: ClassVar[List[Tuple[str, str]]] = [("id", "desc")]
    sort_specs: List[Tuple[str, str]] = [("id", "desc")]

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
        return self.sort_specs[0][0] if self.sort_specs else "id"

    @rx.var
    def sort_dir(self) -> str:
        return self.sort_specs[0][1] if self.sort_specs else "desc"

    _current_page: int = 1
    _all_pages: int = 1
    _limit: int = 20

    def _load_catalog_options(self):
        self.lookup_init_slot(
            "filter_catalog",
            "product_catalog",
            selected_id=self.filter_catalog_id or LOOKUP_ALL,
            allow_all=True,
        )

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "filter_catalog":
            self.filter_catalog_id = ALL if item_id in ("", LOOKUP_ALL) else item_id
            self._current_page = 1
            self._load_list()

    def _catalog_filter(self) -> Optional[int]:
        if self.filter_catalog_id and self.filter_catalog_id != ALL:
            return int(self.filter_catalog_id)
        return None

    def _load_list(self):
        count_items = UnitsReportService().get_units_count(
            self.search_str, self._catalog_filter(), accounting=self.filter_accounting
        )
        self._all_pages, self.items = UnitsReportService().get_units_paginated(
            page=self._current_page,
            limit=self._limit,
            count_items=count_items,
            search=self.search_str,
            catalog_id=self._catalog_filter(),
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
            accounting=self.filter_accounting,
        )

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def get_current_page(self) -> str:
        return str(self._current_page)

    @rx.var
    def get_all_pages(self) -> str:
        return str(self._all_pages)

    @rx.var
    def get_search_str(self) -> str:
        return self.search_str if self.search_str is not None else ""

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
        self._current_page = 1
        self._load_list()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.REPORTS_UNITS)
        if guard is not None:
            yield guard
            return

        self.in_progress = True
        self.sort_specs = list(self.DEFAULT_SORT_SPECS)
        self._limit = SettingsService.get_int("default_page_size")
        self._current_page = 1
        self.search_str = None
        self.filter_catalog_id = ALL
        self.filter_accounting = ALL
        self._load_catalog_options()
        self._load_list()
        self.in_progress = False

    @rx.event
    def on_change_search_str(self, value: str):
        # Гарячий пошук: фільтруємо одразу по вводу (з debounce у полі).
        self.search_str = value if value != "" else None
        self._current_page = 1
        self._load_list()

    @rx.event
    def on_change_filter_accounting(self, value: str):
        self.filter_accounting = value
        self._current_page = 1
        self._load_list()

    @rx.event
    def current_page_increment(self):
        if self._current_page + 1 <= self._all_pages:
            self._current_page += 1
            self._load_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def current_page_decrement(self):
        if self._current_page > 1:
            self._current_page -= 1
            self._load_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def on_change_current_page(self, value: str):
        if value != "" and 0 < int(value) <= self._all_pages:
            self._current_page = int(value)
            self._load_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)


class ViewUnitsReportState(AppState):
    in_process: bool = True

    unit: Optional[Product] = None
    acquisition_cost: Optional[float] = None
    history_rows: List[Tuple[str, str, str, str, str, str, str]] = []

    def _load_unit(self, id: int):
        self.unit = ProductService().get_by_id_with_relationships(id)
        if self.unit is None:
            self.history_rows = []
            self.acquisition_cost = None
            return
        self.acquisition_cost = ProductService().get_acquisition_cost(id)
        rows: List[Tuple[str, str, str, str, str, str, str]] = []
        for m in MovementService().get_history_by_product_id(id):
            type_title = movements_type_list.get(m.type, "—")
            status_title = (
                movements_status_list[m.status]
                if 0 <= m.status < len(movements_status_list)
                else "—"
            )
            src = m.incoming_storage.title if m.incoming_storage is not None else "—"
            dst = m.destination_storage.title if m.destination_storage is not None else "—"
            route = f"{src} → {dst}"
            src_owner = m.incoming_owner.title if m.incoming_owner is not None else "—"
            dst_owner = m.destination_owner.title if m.destination_owner is not None else "—"
            owner_route = f"{src_owner} → {dst_owner}"
            url = routes.movement_view_url(m.type, m.id)
            rows.append((str(m.id), type_title, m.date, route, owner_route, status_title, url))
        self.history_rows = rows

    @rx.var
    def unit_title(self) -> str:
        return (
            self.unit.product_catalog.title
            if self.unit is not None and self.unit.product_catalog is not None
            else "—"
        )

    @rx.var
    def unit_unit(self) -> str:
        return (
            self.unit.product_catalog.unit
            if self.unit is not None and self.unit.product_catalog is not None
            else "—"
        )

    @rx.var
    def unit_capacity_unit(self) -> str:
        if self.unit is None or self.unit.product_catalog is None:
            return "—"
        return (self.unit.product_catalog.capacity_unit or "").strip() or "—"

    @rx.var
    def unit_serial(self) -> str:
        return self.unit.serial_number if self.unit is not None and self.unit.serial_number else "—"

    @rx.var
    def unit_storage(self) -> str:
        return self.unit.storage.title if self.unit is not None and self.unit.storage is not None else "—"

    @rx.var
    def unit_owner(self) -> str:
        return self.unit.owner.title if self.unit is not None and self.unit.owner is not None else "—"

    @rx.var
    def unit_divisible(self) -> bool:
        return (
            self.unit.product_catalog.divisible
            if self.unit is not None and self.unit.product_catalog is not None
            else False
        )

    @rx.var
    def unit_uniq(self) -> bool:
        return (
            self.unit.product_catalog.uniq
            if self.unit is not None and self.unit.product_catalog is not None
            else False
        )

    @rx.var
    def unit_count(self) -> str:
        return format_amount(self.unit.count) if self.unit is not None else "—"

    @rx.var
    def unit_fill_percent(self) -> int:
        # Заповненість полоси у відсотках (Progress приймає лише int). Без
        # фіксованої ємності — завжди повна (100%).
        if self.unit is None or self.unit.product_catalog is None:
            return 0
        catalog = self.unit.product_catalog
        if catalog.no_fixed_capacity:
            return 100
        if not catalog.capacity or catalog.capacity <= 0:
            return 0
        return int(min(100, round((self.unit.count / catalog.capacity) * 100)))

    @rx.var
    def unit_remain_label(self) -> str:
        if self.unit is None or self.unit.product_catalog is None:
            return "—"
        count = format_amount(self.unit.count)
        cap_unit = measure_unit(
            True,
            self.unit.product_catalog.unit,
            self.unit.product_catalog.capacity_unit,
        )
        suffix = f" {cap_unit}" if cap_unit else ""
        if self.unit.product_catalog.no_fixed_capacity:
            return f"{count}/∞{suffix}"
        return f"{count}/{format_amount(self.unit.product_catalog.capacity)}{suffix}"

    @rx.var
    def unit_excluded(self) -> bool:
        return self.unit is not None and self.unit.excluded_from_accounting

    @rx.var
    def acquisition_cost_display(self) -> str:
        if self.acquisition_cost is None:
            return "—"
        return f"{self.acquisition_cost:.2f}"

    @rx.var
    def has_history(self) -> bool:
        return len(self.history_rows) > 0

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.REPORTS_UNITS)
        if guard is not None:
            yield guard
            return
        self.in_process = True
        self._load_unit(int(id))
        self.in_process = False
        if self.unit is None:
            yield rx.redirect(routes.REPORTS_UNITS)
            yield rx.toast.error("Одиницю ТМЦ не знайдено!")
