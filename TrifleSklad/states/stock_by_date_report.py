import csv
import io
from typing import ClassVar, Dict, List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType, format_amount
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.reports.stock_by_date import StockByDateReportService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin
from TrifleSklad.states.report_dialog_mixin import ReportDialogReturnMixin
from TrifleSklad.utils.clock import now_local

ALL = "all"


def _format_qty(total_count: float, units_count: int, divisible: bool) -> str:
    return format_amount(total_count) if divisible else str(units_count)


class StockByDateReportState(LookupMixin, ReportDialogReturnMixin, AppState):
    in_progress: bool = True
    table_loading: bool = False

    # (catalog_id, title, units_count_str, total_qty_str, unit)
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

    target_date: str = ""
    filter_category: str = ""
    filter_storage: str = ""
    filter_accounting: str = ALL
    include_warehouse: bool = True
    include_site: bool = False
    include_department: bool = False
    include_client: bool = False

    search_text: str = ""

    # Перше модальне вікно: розподіл обраного ТМЦ по складах на дату.
    is_storages_open: bool = False
    selected_catalog_id: int = -1
    selected_catalog_title: str = ""
    # (storage_id, storage_title, units_count_str, total_qty_str, unit)
    storage_rows: List[Tuple[int, str, str, str, str]] = []

    # Друге модальне вікно: одиниці обраного ТМЦ на обраному складі на дату.
    is_units_open: bool = False
    selected_storage_id: int = -1
    selected_storage_title: str = ""
    # (unit_id_str, serial_number, qty_str, unit)
    unit_rows: List[Tuple[str, str, str, str]] = []

    # Діалог налаштувань експорту в .csv зі сторінки звіту.
    is_export_dialog_open: bool = False
    export_split_by_storage: bool = False

    _initialized: bool = False

    def _excluded_types(self) -> List[int]:
        excluded: List[int] = []
        if not self.include_warehouse:
            excluded.append(StorageType.WAREHOUSE)
        if not self.include_site:
            excluded.append(StorageType.TECHNICAL_SITE)
        if not self.include_department:
            excluded.append(StorageType.DEPARTMENT)
        if not self.include_client:
            excluded.append(StorageType.CLIENT)
        return excluded

    def _allowed_storage_types(self) -> List[int]:
        allowed: List[int] = []
        if self.include_warehouse:
            allowed.append(StorageType.WAREHOUSE)
        if self.include_site:
            allowed.append(StorageType.TECHNICAL_SITE)
        if self.include_department:
            allowed.append(StorageType.DEPARTMENT)
        if self.include_client:
            allowed.append(StorageType.CLIENT)
        return allowed

    def _init_lookup_slots(self):
        self.lookup_init_slot(
            "filter_storage",
            "storage",
            filters={"type_in": self._allowed_storage_types()},
            selected_id=self.filter_storage or LOOKUP_ALL,
            allow_all=True,
        )

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "filter_storage":
            self.filter_storage = "" if item_id in ("", LOOKUP_ALL) else item_id

    def _load_filter_options(self):
        self.list_categories = ProductCategoryService().get_hierarchy_options()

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
        grouped = StockByDateReportService().get_stock_on_date_grouped(
            target_date=self.target_date or None,
            storage_id=int(self.filter_storage) if self.filter_storage else None,
            exclude_types=self._excluded_types(),
            category_id=int(self.filter_category) if self.filter_category else None,
            search=self.search_text or None,
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
            accounting=self.filter_accounting,
        )
        self.rows = [
            (
                catalog_id,
                title,
                str(units_count),
                _format_qty(total_count, units_count, divisible),
                unit,
            )
            for (
                catalog_id,
                title,
                unit,
                total_count,
                units_count,
                divisible,
            ) in grouped
        ]

    @rx.var
    def has_rows(self) -> bool:
        return len(self.rows) > 0

    @rx.var
    def filter_category_value(self) -> str:
        return self.filter_category if self.filter_category != "" else ALL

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
        guard = self.access_guard(Action.REPORTS_STOCK_BY_DATE)
        if guard is not None:
            yield guard
            return

        self.in_progress = True
        self._load_filter_options()

        if not self._initialized:
            self._initialized = True
            self.sort_specs = list(self.DEFAULT_SORT_SPECS)
            self.target_date = now_local().strftime("%Y-%m-%d")
            self.filter_category = ""
            self.filter_storage = ""
            self.filter_accounting = ALL
            self.include_warehouse = True
            self.include_site = False
            self.include_department = False
            self.include_client = False
            self.search_text = ""
            self.is_storages_open = False
            self.selected_catalog_id = -1
            self.selected_catalog_title = ""
            self.storage_rows = []
            self.is_units_open = False
            self.selected_storage_id = -1
            self.selected_storage_title = ""
            self.unit_rows = []
            self.is_export_dialog_open = False
            self.export_split_by_storage = False
            self.table_loading = False

        self._init_lookup_slots()
        self._reload()

        if self._should_keep_dialog_on_load() and (self.is_storages_open or self.is_units_open):
            if self.is_storages_open and self.selected_catalog_id != -1:
                self._load_storages(self.selected_catalog_id, self.selected_catalog_title)
            if (
                self.is_units_open
                and self.selected_catalog_id != -1
                and self.selected_storage_id != -1
            ):
                self._load_units(self.selected_storage_id, self.selected_storage_title)
        else:
            self.close_storages()

        self.in_progress = False

    @rx.event
    def on_change_target_date(self, value: str):
        self.target_date = value

    @rx.event
    def on_change_search_text(self, value: str):
        self.search_text = value

    @rx.event
    def on_change_category(self, value: str):
        self.filter_category = "" if value == ALL else value

    @rx.event
    def on_change_accounting(self, value: str):
        self.filter_accounting = value

    @rx.event
    def on_change_include_warehouse(self, value: bool):
        self.include_warehouse = value
        self._sync_storage_filter()

    @rx.event
    def on_change_include_site(self, value: bool):
        self.include_site = value
        self._sync_storage_filter()

    @rx.event
    def on_change_include_department(self, value: bool):
        self.include_department = value
        self._sync_storage_filter()

    @rx.event
    def on_change_include_client(self, value: bool):
        self.include_client = value
        self._sync_storage_filter()

    @rx.event
    def apply_filters(self):
        self.table_loading = True
        yield
        self._reload()
        self.table_loading = False

    @rx.event
    def reset_filters(self):
        self.sort_specs = list(self.DEFAULT_SORT_SPECS)
        self.target_date = now_local().strftime("%Y-%m-%d")
        self.filter_category = ""
        self.filter_storage = ""
        self.filter_accounting = ALL
        self.include_warehouse = True
        self.include_site = False
        self.include_department = False
        self.include_client = False
        self.search_text = ""
        self._init_lookup_slots()
        self.table_loading = True
        yield
        self._reload()
        self.table_loading = False

    # --- Модальне вікно №1: наявність обраного ТМЦ по складах ---

    def _load_storages(self, catalog_id: int, catalog_title: str) -> None:
        self.selected_catalog_id = catalog_id
        self.selected_catalog_title = catalog_title
        rows = StockByDateReportService().get_stock_on_date_by_storage(
            target_date=self.target_date or None,
            catalog_id=catalog_id,
            storage_id=int(self.filter_storage) if self.filter_storage else None,
            exclude_types=self._excluded_types(),
            category_id=int(self.filter_category) if self.filter_category else None,
            search=self.search_text or None,
            accounting=self.filter_accounting,
        )
        self.storage_rows = [
            (
                sid,
                stitle,
                str(units_count),
                _format_qty(total_count, units_count, divisible),
                unit,
            )
            for (
                _cid,
                _ctitle,
                unit,
                divisible,
                sid,
                stitle,
                total_count,
                units_count,
            ) in rows
        ]

    @rx.event
    def open_storages(self, catalog_id: int, catalog_title: str):
        self._clear_dialog_return()
        self._load_storages(catalog_id, catalog_title)
        self.is_storages_open = True

    @rx.event
    def set_storages_open(self, value: bool):
        # Коли поверх першого діалогу відкрито другий (is_units_open), клік усередині
        # другого діалогу викликає onOpenChange(False) у першого через DismissableLayer.
        # Ігноруємо таке автозакриття, щоб обидва діалоги лишалися відкритими.
        if not value and self.is_units_open:
            return
        self.is_storages_open = value
        if not value:
            self._clear_dialog_return()
            self.storage_rows = []
            self.selected_catalog_id = -1
            self.selected_catalog_title = ""
            self.is_units_open = False
            self.unit_rows = []
            self.selected_storage_id = -1
            self.selected_storage_title = ""

    @rx.event
    def close_storages(self):
        self._clear_dialog_return()
        self.is_units_open = False
        self.unit_rows = []
        self.selected_storage_id = -1
        self.selected_storage_title = ""
        self.is_storages_open = False
        self.storage_rows = []
        self.selected_catalog_id = -1
        self.selected_catalog_title = ""

    # --- Модальне вікно №2: одиниці обраного ТМЦ на обраному складі ---

    def _load_units(self, storage_id: int, storage_title: str) -> None:
        self.selected_storage_id = storage_id
        self.selected_storage_title = storage_title
        units = StockByDateReportService().get_stock_on_date_units(
            target_date=self.target_date or None,
            catalog_id=self.selected_catalog_id,
            storage_id=storage_id,
            search=self.search_text or None,
            accounting=self.filter_accounting,
        )
        self.unit_rows = [
            (
                str(uid),
                sn if sn else "—",
                format_amount(amount) if divisible else "1",
                unit,
            )
            for uid, sn, amount, unit, divisible in units
        ]

    @rx.event
    def open_units(self, storage_id: int, storage_title: str):
        self._clear_dialog_return()
        self._load_units(storage_id, storage_title)
        self.is_units_open = True

    @rx.event
    def set_units_open(self, value: bool):
        self.is_units_open = value
        if not value:
            self._clear_dialog_return()
            self.unit_rows = []
            self.selected_storage_id = -1
            self.selected_storage_title = ""

    # --- Експорт у .csv ---

    @rx.event
    def open_export_dialog(self):
        self.is_export_dialog_open = True

    @rx.event
    def set_export_dialog_open(self, value: bool):
        self.is_export_dialog_open = value

    @rx.event
    def set_export_split_by_storage(self, value: bool):
        self.export_split_by_storage = value

    @rx.event
    def confirm_export_csv(self):
        """Експорт головної таблиці залишків на дату в .csv з урахуванням
        налаштування `export_split_by_storage`."""
        self.is_export_dialog_open = False

        grouped = StockByDateReportService().get_stock_on_date_grouped(
            target_date=self.target_date or None,
            storage_id=int(self.filter_storage) if self.filter_storage else None,
            exclude_types=self._excluded_types(),
            category_id=int(self.filter_category) if self.filter_category else None,
            search=self.search_text or None,
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
            accounting=self.filter_accounting,
        )
        if not grouped:
            return rx.toast.warning("Немає даних для експорту")

        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=",")

        if not self.export_split_by_storage:
            writer.writerow(
                ["Назва позиції", "Одиниць ТМЦ", "Кількість", "Од. виміру"]
            )
            for (
                _catalog_id,
                title,
                unit,
                total_count,
                units_count,
                divisible,
            ) in grouped:
                writer.writerow(
                    [
                        title,
                        str(units_count),
                        _format_qty(total_count, units_count, divisible),
                        unit,
                    ]
                )
        else:
            writer.writerow(
                [
                    "Назва позиції",
                    "Місце зберігання",
                    "Одиниць ТМЦ",
                    "Кількість",
                    "Од. виміру",
                ]
            )
            by_storage = StockByDateReportService().get_stock_on_date_by_storage(
                target_date=self.target_date or None,
                storage_id=int(self.filter_storage) if self.filter_storage else None,
                exclude_types=self._excluded_types(),
                category_id=int(self.filter_category) if self.filter_category else None,
                search=self.search_text or None,
                accounting=self.filter_accounting,
            )
            storages_by_catalog: Dict[int, List[tuple]] = {}
            for row in by_storage:
                storages_by_catalog.setdefault(row[0], []).append(row)

            for (
                catalog_id,
                title,
                unit,
                total_count,
                units_count,
                divisible,
            ) in grouped:
                writer.writerow(
                    [
                        title,
                        "Усього",
                        str(units_count),
                        _format_qty(total_count, units_count, divisible),
                        unit,
                    ]
                )
                for (
                    _cid,
                    _ctitle,
                    _unit,
                    _div,
                    _sid,
                    stitle,
                    st_total,
                    st_units,
                ) in storages_by_catalog.get(catalog_id, []):
                    writer.writerow(
                        [
                            title,
                            stitle,
                            str(st_units),
                            _format_qty(st_total, st_units, divisible),
                            unit,
                        ]
                    )

        data = buf.getvalue().encode("utf-8-sig")
        date_part = self.target_date if self.target_date else "current"
        timestamp = now_local().strftime("%Y%m%d_%H%M%S")
        filename = f"stock_by_date_{date_part}_{timestamp}.csv"
        return rx.download(data=data, filename=filename)

    @rx.event
    def export_modal_csv(self):
        """Прямий експорт у .csv з першого модального вікна (розбивка по складах
        для обраної позиції каталогу без діалогу налаштувань)."""
        if self.selected_catalog_id == -1:
            return

        by_storage = StockByDateReportService().get_stock_on_date_by_storage(
            target_date=self.target_date or None,
            catalog_id=self.selected_catalog_id,
            storage_id=int(self.filter_storage) if self.filter_storage else None,
            exclude_types=self._excluded_types(),
            category_id=int(self.filter_category) if self.filter_category else None,
            search=self.search_text or None,
            accounting=self.filter_accounting,
        )
        if not by_storage:
            return rx.toast.warning("Немає даних для експорту")

        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=",")
        writer.writerow(
            [
                "Назва позиції",
                "Місце зберігання",
                "Одиниць ТМЦ",
                "Кількість",
                "Од. виміру",
            ]
        )

        cat_title = by_storage[0][1]
        unit = by_storage[0][2]
        divisible = by_storage[0][3]
        total_amount = sum(r[6] for r in by_storage)
        total_units = sum(r[7] for r in by_storage)

        writer.writerow(
            [
                cat_title,
                "Усього",
                str(total_units),
                _format_qty(total_amount, total_units, divisible),
                unit,
            ]
        )
        for (
            _cid,
            _ctitle,
            _unit,
            _div,
            _sid,
            stitle,
            st_total,
            st_units,
        ) in by_storage:
            writer.writerow(
                [
                    cat_title,
                    stitle,
                    str(st_units),
                    _format_qty(st_total, st_units, divisible),
                    unit,
                ]
            )

        data = buf.getvalue().encode("utf-8-sig")
        date_part = self.target_date if self.target_date else "current"
        timestamp = now_local().strftime("%Y%m%d_%H%M%S")
        filename = f"stock_by_date_catalog_{self.selected_catalog_id}_{date_part}_{timestamp}.csv"
        return rx.download(data=data, filename=filename)
