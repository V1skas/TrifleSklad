from typing import Any, List, Optional, Tuple, cast

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType, format_amount
from TrifleSklad.models import ProductCatalog, ProductCategory
from TrifleSklad.movement.list_mixin import SCROLL_TOP_SCRIPT
from TrifleSklad.services.catalog_dto import (
    CatalogMovementRow,
    CatalogProductRow,
    CatalogUnitRow,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.storage import StorageService
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.catalog_inspector_mixin import (
    CatalogInspectorMixin,
    measure_catalog_table_event,
)
from TrifleSklad.states.catalog_view_mixin import CatalogViewMixin
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin

ALL = "all"


def _parse_positive_capacity(value: str) -> float:
    """Розбирає рядок у додатне дробове число (ємність); інакше 0."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0
    return parsed if parsed > 0 else 0


class CategoryCreateMixin(rx.State, mixin=True):
    """Створення нової категорії прямо з форми товару."""

    is_create_category_open: bool = False
    new_category_title: str = ""
    new_category_description: str = ""

    def _reset_new_category(self):
        self.new_category_title = ""
        self.new_category_description = ""

    @rx.event
    def open_create_category(self):
        self._reset_new_category()
        self.is_create_category_open = True

    @rx.event
    def set_create_category_open(self, value: bool):
        self.is_create_category_open = value

    @rx.event
    def set_new_category_title(self, value: str):
        self.new_category_title = value

    @rx.event
    def set_new_category_description(self, value: str):
        self.new_category_description = value

    @rx.event
    async def create_category(self):
        host = cast(Any, self)
        if not host.has_permission(Action.CATEGORIES_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return

        title = self.new_category_title.strip()
        if title == "":
            yield rx.toast.error("Вкажіть назву категорії!")
            return

        actor_login = host.user.login if host.user is not None else ""
        category = ProductCategory(
            title=title,
            description=self.new_category_description.strip() or None,
        )
        try:
            new_category = ProductCategoryService().add_one(category, actor_login)
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")
            return

        host._load_categories()
        host.item.id_category = new_category.id
        self.is_create_category_open = False
        self._reset_new_category()
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()
        yield rx.toast.success("Категорію створено та обрано!")


class ListProductsState(LookupMixin, CatalogInspectorMixin, AppState):
    HISTORY_TABLE = "products"
    HISTORY_ACTION = Action.PRODUCTS_HISTORY
    HISTORY_DETAIL_ACTION = Action.PRODUCTS_HISTORY_DETAIL
    DEFAULT_SORT_SPECS = [("title", "asc")]
    DEFAULT_DRAWER_TAB = "units"

    in_progress: bool = True
    items: List[CatalogProductRow] = []
    unit_items: List[CatalogUnitRow] = []
    view_mode: str = "positions"
    search_str: str = ""
    chip_filter: str = "all"
    active_category_id: str = ALL
    breadcrumbs: List[Tuple[str, str]] = []

    # Дані активного Drawer
    selected_item: Optional[CatalogProductRow] = None
    drawer_units: List[UnitDetailRow] = []
    drawer_units_has_more: bool = False
    drawer_units_offset: int = 0
    drawer_units_search: str = ""
    drawer_units_storage_id: str = ALL
    drawer_breakdown: List[StorageBreakdownRow] = []
    drawer_movements: List[CatalogMovementRow] = []

    @rx.var
    def is_units_mode(self) -> bool:
        return self.view_mode == "units"

    @rx.var
    def has_items(self) -> bool:
        if self.view_mode == "units":
            return len(self.unit_items) > 0
        return len(self.items) > 0

    @rx.var
    def has_active_filters(self) -> bool:
        return (
            bool(self.search_str.strip())
            or self.chip_filter != "all"
            or self.active_category_id != ALL
        )

    @rx.var
    def has_breadcrumbs(self) -> bool:
        return self.active_category_id != ALL and len(self.breadcrumbs) > 0

    @rx.var
    def active_category_int(self) -> int:
        return int(self.active_category_id) if self.active_category_id.isdigit() else 0

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    @rx.var
    def can_view_storages(self) -> bool:
        return Action.STORAGE_VIEW in self.user_actions

    @rx.var
    def can_view_clients(self) -> bool:
        return Action.CLIENT_VIEW in self.user_actions

    @rx.var
    def drawer_title(self) -> str:
        return self.selected_item.title if self.selected_item is not None else ""

    @rx.var
    def drawer_subtitle(self) -> str:
        if self.selected_item is None:
            return ""
        unit = self.selected_item.unit or "без од. вим."
        if self.selected_item.divisible and self.selected_item.capacity_unit:
            return f"{self.selected_item.category_title} • {unit} / {self.selected_item.capacity_unit}"
        return f"{self.selected_item.category_title} • {unit}"

    @rx.var
    def drawer_capacity_label(self) -> str:
        if self.selected_item is None:
            return "—"
        if self.selected_item.divisible and self.selected_item.capacity_unit:
            return f"{self.selected_item.capacity_label} {self.selected_item.capacity_unit}".strip()
        return self.selected_item.capacity_label

    @rx.var
    def drawer_total_stock_label(self) -> str:
        return self.selected_item.total_stock_label if self.selected_item is not None else "0"

    @rx.var
    def drawer_units_count_label(self) -> str:
        if self.selected_item is None:
            return "0"
        return f"{self.selected_item.units_count_label} {self.selected_item.whole_unit_label}".strip()

    @rx.var
    def drawer_storages_count(self) -> int:
        return self.selected_item.storages_count if self.selected_item is not None else 0

    @rx.var
    def drawer_description(self) -> str:
        return (self.selected_item.description or "—") if self.selected_item is not None else "—"

    def _load_breadcrumbs(self) -> None:
        if self.active_category_id != ALL and self.active_category_id.isdigit():
            self.breadcrumbs = ProductCategoryService().get_breadcrumb_nodes(
                int(self.active_category_id)
            )
        else:
            self.breadcrumbs = []

    def _reload_list(self) -> None:
        svc = ProductCatalogService()
        if self.view_mode == "units":
            self.total_count, self._all_pages, self.unit_items = svc.get_units_page_by_branch(
                category_id=self.active_category_id,
                search_str=self.search_str,
                chip_filter=self.chip_filter,
                sort_specs=self.sort_specs,
                page=self._current_page,
                limit=self._limit_items,
            )
            self.items = []
        else:
            self.total_count, self._all_pages, self.items = svc.get_page_with_stats(
                page=self._current_page,
                limit=self._limit_items,
                search_str=self.search_str,
                category_id=self.active_category_id,
                chip_filter=self.chip_filter,
                sort_specs=self.sort_specs,
            )
            self.unit_items = []
        if self._current_page > self._all_pages:
            self._current_page = self._all_pages

    def _reset_drawer_payload(self) -> None:
        self.drawer_units = []
        self.drawer_units_has_more = False
        self.drawer_units_offset = 0
        self.drawer_units_search = ""
        self.drawer_units_storage_id = ALL
        self.lookup_init_slot(
            "drawer_units_storage",
            "storage",
            selected_id=LOOKUP_ALL,
            allow_all=True,
        )
        self.drawer_breakdown = []
        self.drawer_movements = []
        self.history_entries = []
        self.history_has_more = False

    def _load_drawer_units(self, *, reset: bool) -> None:
        if self.selected_id <= 0:
            return
        offset = 0 if reset else self.drawer_units_offset
        storage_id = (
            int(self.drawer_units_storage_id)
            if self.drawer_units_storage_id.isdigit()
            else None
        )
        rows, has_more = ProductCatalogService().get_units_for_catalog(
            self.selected_id,
            storage_id=storage_id,
            search=self.drawer_units_search,
            limit=self.DRAWER_UNITS_LIMIT,
            offset=offset,
        )
        if reset:
            self.drawer_units = rows
            self.drawer_units_offset = len(rows)
        else:
            self.drawer_units = self.drawer_units + rows
            self.drawer_units_offset = offset + len(rows)
        self.drawer_units_has_more = has_more

    def _load_drawer_tab(self, tab: str) -> None:
        svc = ProductCatalogService()
        if tab == "units":
            if "drawer_units_storage" not in self.lookup_slots:
                self.lookup_init_slot(
                    "drawer_units_storage",
                    "storage",
                    selected_id=self.drawer_units_storage_id or LOOKUP_ALL,
                    allow_all=True,
                )
            self._load_drawer_units(reset=True)
        elif tab == "summary":
            self.drawer_breakdown = svc.get_storage_breakdown(self.selected_id)
        elif tab == "movements":
            self.drawer_movements = svc.get_recent_movements(self.selected_id, limit=20)
        elif tab == "history":
            self._load_history(self.selected_id)

    def _check_can_delete(self, item_id: int) -> Tuple[bool, str]:
        return ProductCatalogService().can_delete(item_id)

    def _execute_delete(self, item_id: int) -> bool:
        actor = self.user.login if self.user is not None else ""
        return ProductCatalogService().delete_one(item_id, actor)

    async def _after_delete_refresh(self) -> None:
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()

    def apply_category_from_sidebar(self, cat_id: str) -> None:
        self.active_category_id = cat_id or ALL
        self._current_page = 1
        self._load_breadcrumbs()
        self._reload_list()

    def refresh_after_category_change(self, cat_id: str) -> None:
        self.active_category_id = cat_id or ALL
        self._load_breadcrumbs()
        self._reload_list()

    @rx.event
    async def on_load(self):
        guard = self.access_guard(Action.PRODUCTS_LIST)
        if guard is not None:
            yield guard
            return
        try:
            self.in_progress = True
            self._limit_items = self._resolve_initial_limit(
                SettingsService.get_int("default_page_size")
            )
            qparams = self.router.url.query_parameters
            cat_q = qparams.get("cat", "")
            chip_q = qparams.get("chip", "")
            is_returning = self._consume_return_flag()

            if cat_q or chip_q:
                self._initialized = True
                self.view_mode = "positions"
                self.sort_specs = [("title", "asc")]
                self.search_str = ""
                self.active_category_id = cat_q if cat_q else ALL
                self.chip_filter = chip_q if chip_q else "all"
                self._current_page = 1
                self.is_drawer_open = False
                self.selected_id = 0
                self.selected_item = None
                self._loaded_drawer_tabs = []
                self._reset_drawer_payload()
            elif not is_returning:
                self._initialized = True
                self.view_mode = "positions"
                self.sort_specs = [("title", "asc")]
                self.search_str = ""
                self.chip_filter = "all"
                self.active_category_id = ALL
                self._current_page = 1
                self.is_drawer_open = False
                self.selected_id = 0
                self.selected_item = None
                self._loaded_drawer_tabs = []
                self._reset_drawer_payload()

            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.active_category_id = self.active_category_id

            self._load_breadcrumbs()
            self._reload_list()

            if is_returning and self.is_drawer_open and self.selected_id > 0:
                matched = next((r for r in self.items if r.id == self.selected_id), None)
                if matched is not None:
                    self.selected_item = matched
                self._loaded_drawer_tabs = []
                self._load_drawer_tab(self.active_drawer_tab)
                self._loaded_drawer_tabs = [self.active_drawer_tab]

            self.in_progress = False
            yield measure_catalog_table_event(ListProductsState.apply_viewport_page_size)
        except Exception:
            self.in_progress = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.event
    def set_view_mode(self, value: str | list[str]):
        mode = value[0] if isinstance(value, list) else value
        if mode not in ("positions", "units") or mode == self.view_mode:
            return
        self.view_mode = mode
        self._current_page = 1
        self.sort_specs = [("id", "desc")] if mode == "units" else [("title", "asc")]
        if mode == "units":
            self.is_drawer_open = False
        self._reload_list()
        return measure_catalog_table_event(ListProductsState.apply_viewport_page_size)

    @rx.event
    def set_search_str(self, value: str):
        self.search_str = value
        self._current_page = 1
        self._reload_list()

    @rx.event
    def set_chip_filter(self, chip: str):
        self.chip_filter = chip
        self._current_page = 1
        self._reload_list()

    @rx.event
    async def select_breadcrumb(self, cat_id: str):
        self.active_category_id = cat_id or ALL
        self._current_page = 1
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.active_category_id = self.active_category_id
        self._load_breadcrumbs()
        self._reload_list()
        return measure_catalog_table_event(ListProductsState.apply_viewport_page_size)

    @rx.event
    async def reset_all_filters(self):
        self.search_str = ""
        self.chip_filter = "all"
        self.active_category_id = ALL
        self._current_page = 1
        self.sort_specs = [("id", "desc")] if self.view_mode == "units" else [("title", "asc")]
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.active_category_id = ALL
        self._load_breadcrumbs()
        self._reload_list()
        yield rx.call_script(SCROLL_TOP_SCRIPT)
        yield measure_catalog_table_event(ListProductsState.apply_viewport_page_size)

    @rx.event
    def open_row_drawer(self, item_id: int):
        row = next((r for r in self.items if r.id == item_id), None)
        if row is not None:
            self.selected_item = row
        self._open_drawer_for(item_id, self.DEFAULT_DRAWER_TAB)

    @rx.event
    def set_drawer_units_search(self, value: str):
        self.drawer_units_search = value
        self._load_drawer_units(reset=True)

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "drawer_units_storage":
            self.drawer_units_storage_id = ALL if item_id in ("", LOOKUP_ALL) else item_id
            self._load_drawer_units(reset=True)

    @rx.event
    def load_more_drawer_units(self):
        if self.drawer_units_has_more:
            self._load_drawer_units(reset=False)

    @rx.event
    def open_view_360(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{item_id}")

    @rx.event
    def open_edit_form(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_PRODUCTS_EDIT_ID}{item_id}")

    @rx.event
    def open_unit_view(self, unit_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")

    @rx.event
    def open_breakdown_from_drawer(self, storage_type: int, storage_id: int):
        if storage_id <= 0:
            return
        if storage_type == StorageType.CLIENT:
            if not self.has_permission(Action.CLIENT_VIEW):
                return
            self._keep_drawer_on_return = True
            return rx.redirect(f"{routes.CATALOG_CLIENTS_VIEW_ID}{storage_id}")
        if not self.has_permission(Action.STORAGE_VIEW):
            return
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_STORAGES_VIEW_ID}{storage_id}")

    @rx.event
    def open_movement_from_drawer(self, url: str):
        if not url:
            return
        self._keep_drawer_on_return = True
        return rx.redirect(url)

    @rx.event
    def request_delete_selected(self):
        if not self.has_permission(Action.PRODUCTS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.selected_item is None:
            return
        self._prepare_delete_dialog(self.selected_item.id, self.selected_item.title)

    @rx.event
    def on_click_add(self):
        self._keep_drawer_on_return = True
        return rx.redirect(routes.CATALOG_PRODUCTS_ADD)


class AddProductsState(CategoryCreateMixin, AppState):
    item: ProductCatalog = ProductCatalog()
    in_process: bool = False
    list_categories: List[Tuple[str, str]] = []
    all_units_cache: List[str] = []
    capacity_input: str = "0"

    def _load_categories(self):
        self.list_categories = ProductCategoryService().get_hierarchy_options()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.PRODUCTS_CREATE)
        if guard is not None:
            yield guard
            return
        self.item = ProductCatalog()
        self.capacity_input = "0"
        self._load_categories()
        self.all_units_cache = ProductCatalogService().get_list_units()

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return self.item.description if self.item is not None and self.item.description is not None else ""

    @rx.var
    def category_id(self) -> str:
        return str(self.item.id_category) if self.item is not None and self.item.id_category is not None else ""

    @rx.var
    def unit(self) -> str:
        return self.item.unit if self.item is not None and self.item.unit is not None else ""

    @rx.var
    def capacity_unit(self) -> str:
        return self.item.capacity_unit if self.item is not None and self.item.capacity_unit is not None else ""

    @rx.var
    def divisible(self) -> bool:
        return bool(self.item.divisible) if self.item is not None else False

    @rx.var
    def uniq(self) -> bool:
        return bool(self.item.uniq) if self.item is not None else False

    @rx.var
    def no_fixed_capacity(self) -> bool:
        return bool(self.item.no_fixed_capacity) if self.item is not None else False

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_category_id(self, value: str):
        self.item.id_category = int(value) if value.isdigit() and int(value) > 0 else None

    @rx.event
    def set_unit(self, value: str):
        self.item.unit = value

    @rx.event
    def set_capacity_unit(self, value: str):
        if self.item.uniq or not self.item.divisible:
            return
        self.item.capacity_unit = value if value != "" else None

    @rx.event
    def set_divisible(self, value: bool):
        if self.item.uniq:
            self.item.divisible = False
            return
        self.item.divisible = value
        if not value:
            self.item.no_fixed_capacity = False
            self.item.capacity_unit = None

    @rx.event
    def set_capacity(self, value: str):
        self.capacity_input = value
        if self.item.uniq:
            self.item.capacity = 1
            return
        if self.item.no_fixed_capacity:
            self.item.capacity = 0
            return
        self.item.capacity = _parse_positive_capacity(value)

    @rx.event
    def set_no_fixed_capacity(self, value: bool):
        if self.item.uniq or not self.item.divisible:
            self.item.no_fixed_capacity = False
            return
        self.item.no_fixed_capacity = value
        if value:
            self.item.capacity = 0
            self.capacity_input = "0"

    @rx.event
    def set_uniq(self, value: bool):
        self.item.uniq = value
        if value:
            self.item.divisible = False
            self.item.capacity = 1
            self.item.no_fixed_capacity = False
            self.item.capacity_unit = None
            self.capacity_input = "1"

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.PRODUCTS_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Вкажіть назву товару!")
            return
        if self.item.id_category is None:
            yield rx.toast.warning("Оберіть категорію товару!")
            return
        if self.item.uniq and self.item.divisible:
            yield rx.toast.warning("Товар із серійним номером не може бути подільним!")
            return
        if (
            self.item.divisible
            and not self.item.no_fixed_capacity
            and (self.item.capacity is None or self.item.capacity <= 0)
        ):
            yield rx.toast.warning("Для подільного ТМЦ потрібно вказати додатну місткість!")
            return
        if self.item.divisible:
            cap_unit = (self.item.capacity_unit or "").strip()
            if not cap_unit:
                yield rx.toast.warning("Для подільного ТМЦ вкажіть одиницю виміру ємності!")
                return
            self.item.capacity_unit = cap_unit
        else:
            self.item.capacity_unit = None
        if self.item.no_fixed_capacity:
            self.item.capacity = 0
        if self.item.uniq:
            self.item.capacity = 1
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = ProductCatalogService().add_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Товар додано!")
            yield rx.redirect(routes.CATALOG_PRODUCTS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class EditProductsState(CategoryCreateMixin, AppState):
    item: ProductCatalog = ProductCatalog()
    in_process: bool = False
    list_categories: List[Tuple[str, str]] = []
    all_units_cache: List[str] = []
    capacity_input: str = "0"

    def _load_categories(self):
        self.list_categories = ProductCategoryService().get_hierarchy_options()

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.PRODUCTS_EDIT)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            item = ProductCatalogService().get_by_id(int(id))
            if item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_PRODUCTS)
                yield rx.toast.error("Запис не знайдено!")
                return
            self.item = item
            self.capacity_input = format_amount(item.capacity) if item.capacity is not None else "0"
            self._load_categories()
            self.all_units_cache = ProductCatalogService().get_list_units()
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return self.item.description if self.item is not None and self.item.description is not None else ""

    @rx.var
    def category_id(self) -> str:
        return str(self.item.id_category) if self.item is not None and self.item.id_category is not None else ""

    @rx.var
    def unit(self) -> str:
        return self.item.unit if self.item is not None and self.item.unit is not None else ""

    @rx.var
    def capacity_unit(self) -> str:
        return self.item.capacity_unit if self.item is not None and self.item.capacity_unit is not None else ""

    @rx.var
    def divisible(self) -> bool:
        return bool(self.item.divisible) if self.item is not None else False

    @rx.var
    def uniq(self) -> bool:
        return bool(self.item.uniq) if self.item is not None else False

    @rx.var
    def no_fixed_capacity(self) -> bool:
        return bool(self.item.no_fixed_capacity) if self.item is not None else False

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_category_id(self, value: str):
        self.item.id_category = int(value) if value.isdigit() and int(value) > 0 else None

    @rx.event
    def set_unit(self, value: str):
        self.item.unit = value

    @rx.event
    def set_capacity_unit(self, value: str):
        if self.item.uniq or not self.item.divisible:
            return
        self.item.capacity_unit = value if value != "" else None

    @rx.event
    def set_divisible(self, value: bool):
        if self.item.uniq:
            self.item.divisible = False
            return
        self.item.divisible = value
        if not value:
            self.item.no_fixed_capacity = False
            self.item.capacity_unit = None

    @rx.event
    def set_capacity(self, value: str):
        self.capacity_input = value
        if self.item.uniq:
            self.item.capacity = 1
            return
        if self.item.no_fixed_capacity:
            self.item.capacity = 0
            return
        self.item.capacity = _parse_positive_capacity(value)

    @rx.event
    def set_no_fixed_capacity(self, value: bool):
        if self.item.uniq or not self.item.divisible:
            self.item.no_fixed_capacity = False
            return
        self.item.no_fixed_capacity = value
        if value:
            self.item.capacity = 0
            self.capacity_input = "0"

    @rx.event
    def set_uniq(self, value: bool):
        self.item.uniq = value
        if value:
            self.item.divisible = False
            self.item.capacity = 1
            self.item.no_fixed_capacity = False
            self.item.capacity_unit = None
            self.capacity_input = "1"

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.PRODUCTS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Вкажіть назву товару!")
            return
        if self.item.id_category is None:
            yield rx.toast.warning("Оберіть категорію товару!")
            return
        if self.item.uniq and self.item.divisible:
            yield rx.toast.warning("Товар із серійним номером не може бути подільним!")
            return
        if (
            self.item.divisible
            and not self.item.no_fixed_capacity
            and (self.item.capacity is None or self.item.capacity <= 0)
        ):
            yield rx.toast.warning("Для подільного ТМЦ потрібно вказати додатну місткість!")
            return
        if self.item.divisible:
            cap_unit = (self.item.capacity_unit or "").strip()
            if not cap_unit:
                yield rx.toast.warning("Для подільного ТМЦ вкажіть одиницю виміру ємності!")
                return
            self.item.capacity_unit = cap_unit
        else:
            self.item.capacity_unit = None
        if self.item.no_fixed_capacity:
            self.item.capacity = 0
        if self.item.uniq:
            self.item.capacity = 1
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = ProductCatalogService().edit_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Товар успішно змінено!")
            yield rx.redirect(routes.CATALOG_PRODUCTS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class ViewProductsState(LookupMixin, CatalogViewMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "products"
    HISTORY_ACTION = Action.PRODUCTS_HISTORY
    HISTORY_DETAIL_ACTION = Action.PRODUCTS_HISTORY_DETAIL
    DEFAULT_TABLE_SORTS = {
        "stocks": [("storage_title", "asc")],
        "units": [("id", "desc")],
        "movements": [("date", "desc")],
    }

    item: Optional[ProductCatalog] = None
    in_process: bool = True

    active_tab: str = "stocks"
    _loaded_tabs: List[str] = []
    breadcrumbs: List[Tuple[str, str]] = []

    stat_total_label: str = "0"
    stat_warehouse_label: str = "0"
    stat_sites_label: str = "0"
    stat_clients_label: str = "0"
    stat_excluded_label: str = "0 од."

    breakdown_rows: List[StorageBreakdownRow] = []
    unit_rows: List[UnitDetailRow] = []
    units_has_more: bool = False
    units_offset: int = 0
    units_search: str = ""
    units_storage_id: str = ALL
    movement_rows: List[CatalogMovementRow] = []
    movements_has_more: bool = False
    movements_offset: int = 0

    delete_dialog_open: bool = False
    delete_allowed: bool = False
    delete_blocked_reason: str = ""

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return (self.item.description or "—") if self.item is not None else "—"

    @rx.var
    def category(self) -> str:
        return self.item.category.title if self.item is not None and self.item.category is not None else "—"

    @rx.var
    def category_breadcrumb_text(self) -> str:
        if self.breadcrumbs:
            return " / ".join(label for _cid, label in self.breadcrumbs)
        return self.category

    @rx.var
    def unit(self) -> str:
        return self.item.unit if self.item is not None and self.item.unit is not None else ""

    @rx.var
    def capacity_unit(self) -> str:
        return self.item.capacity_unit if self.item is not None and self.item.capacity_unit is not None else ""

    @rx.var
    def divisible(self) -> bool:
        return bool(self.item.divisible) if self.item is not None else False

    @rx.var
    def uniq(self) -> bool:
        return bool(self.item.uniq) if self.item is not None else False

    @rx.var
    def capacity(self) -> str:
        return format_amount(self.item.capacity) if self.item is not None and self.item.capacity is not None else "0"

    @rx.var
    def no_fixed_capacity(self) -> bool:
        return bool(self.item.no_fixed_capacity) if self.item is not None else False

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    @rx.var
    def can_view_storages(self) -> bool:
        return Action.STORAGE_VIEW in self.user_actions

    @rx.var
    def can_view_clients(self) -> bool:
        return Action.CLIENT_VIEW in self.user_actions

    def _load_stocks(self) -> None:
        if self.item is None:
            return
        self.breakdown_rows = ProductCatalogService().get_storage_breakdown(
            self.item.id,
            storage_types=self.selected_storage_types,
            sort_specs=self._get_table_sort("stocks"),
        )

    def _load_units(self, *, reset: bool) -> None:
        if self.item is None:
            return
        offset = 0 if reset else self.units_offset
        storage_id = int(self.units_storage_id) if self.units_storage_id.isdigit() else None
        rows, has_more = ProductCatalogService().get_units_for_catalog(
            self.item.id,
            storage_id=storage_id,
            storage_types=self.selected_storage_types,
            search=self.units_search,
            sort_specs=self._get_table_sort("units"),
            limit=50,
            offset=offset,
        )
        if reset:
            self.unit_rows = rows
            self.units_offset = len(rows)
        else:
            self.unit_rows = self.unit_rows + rows
            self.units_offset = offset + len(rows)
        self.units_has_more = has_more

    def _load_movements(self, *, reset: bool) -> None:
        if self.item is None:
            return
        offset = 0 if reset else self.movements_offset
        rows, has_more = ProductCatalogService().get_movements_page(
            self.item.id,
            movement_types=self.selected_movement_types or None,
            sort_specs=self._get_table_sort("movements"),
            limit=50,
            offset=offset,
        )
        if reset:
            self.movement_rows = rows
            self.movements_offset = len(rows)
        else:
            self.movement_rows = self.movement_rows + rows
            self.movements_offset = offset + len(rows)
        self.movements_has_more = has_more

    def _sync_units_storage_options(self) -> None:
        if self.item is None:
            return
        if self.units_storage_id != ALL and self.units_storage_id.isdigit():
            st_obj = StorageService().get_by_id(int(self.units_storage_id))
            if st_obj is not None and st_obj.type not in self.selected_storage_types:
                self.units_storage_id = ALL
        self.lookup_update_filters(
            "units_storage",
            {"type_in": list(self.selected_storage_types)},
            reset_selection=(self.units_storage_id == ALL),
        )

    def _on_table_sort_changed(self, table_key: str) -> None:
        if table_key == "stocks":
            self._load_stocks()
        elif table_key == "units":
            self._load_units(reset=True)
        elif table_key == "movements":
            self._load_movements(reset=True)

    def _on_storage_types_changed(self) -> None:
        if self.item is None:
            return
        other = "units" if self.active_tab == "stocks" else "stocks"
        self._loaded_tabs = [t for t in self._loaded_tabs if t != other]
        if self.active_tab == "stocks":
            self._load_stocks()
            if "stocks" not in self._loaded_tabs:
                self._loaded_tabs = self._loaded_tabs + ["stocks"]
        else:
            self._sync_units_storage_options()
            self._load_units(reset=True)
            if "units" not in self._loaded_tabs:
                self._loaded_tabs = self._loaded_tabs + ["units"]

    def _on_movement_types_changed(self) -> None:
        if self.item is None:
            return
        self._load_movements(reset=True)

    def _ensure_tab_loaded(self, tab: str) -> None:
        if self.item is None or tab in self._loaded_tabs:
            return
        if tab == "stocks":
            self._load_stocks()
        elif tab == "units":
            self._sync_units_storage_options()
            self._load_units(reset=True)
        elif tab == "movements":
            self._load_movements(reset=True)
        elif tab == "history":
            self._load_history(self.item.id)
        self._loaded_tabs = self._loaded_tabs + [tab]

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.PRODUCTS_VIEW)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            svc = ProductCatalogService()
            self.item = svc.get_by_id(int(id))
            if self.item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_PRODUCTS)
                yield rx.toast.error("Запис не знайдено!")
                return

            self.active_tab = "stocks"
            self._loaded_tabs = []
            self._reset_view_filters_and_sorts()
            self.units_search = ""
            self.units_storage_id = ALL
            self.lookup_init_slot(
                "units_storage",
                "storage",
                filters={"type_in": list(self.selected_storage_types)},
                selected_id=LOOKUP_ALL,
                allow_all=True,
            )
            self.breakdown_rows = []
            self.unit_rows = []
            self.units_has_more = False
            self.units_offset = 0
            self.movement_rows = []
            self.movements_has_more = False
            self.movements_offset = 0
            self.history_entries = []
            self.history_has_more = False

            kpi = svc.get_catalog_kpi_stats(self.item.id)
            self.stat_total_label = kpi.total_label
            self.stat_warehouse_label = kpi.warehouse_label
            self.stat_sites_label = kpi.sites_label
            self.stat_clients_label = kpi.clients_label
            self.stat_excluded_label = kpi.excluded_label

            if self.item.id_category is not None:
                self.breadcrumbs = ProductCategoryService().get_breadcrumb_nodes(
                    self.item.id_category
                )
            else:
                self.breadcrumbs = []

            self._ensure_tab_loaded("stocks")
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.event
    def set_active_tab(self, tab: str):
        if not tab:
            return
        self.active_tab = tab
        self._ensure_tab_loaded(tab)

    @rx.event
    def set_units_search(self, value: str):
        self.units_search = value
        self._load_units(reset=True)

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "units_storage":
            self.units_storage_id = ALL if item_id in ("", LOOKUP_ALL) else item_id
            self._load_units(reset=True)

    @rx.event
    def load_more_units(self):
        if self.units_has_more:
            self._load_units(reset=False)

    @rx.event
    def load_more_movements(self):
        if self.movements_has_more:
            self._load_movements(reset=False)

    @rx.event
    def open_unit_row(self, unit_id: int):
        if self.has_permission(Action.REPORTS_UNITS) and unit_id > 0:
            return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")

    @rx.event
    def open_breakdown_row(self, storage_type: int, storage_id: int):
        if storage_id <= 0:
            return
        if storage_type == StorageType.CLIENT:
            if self.has_permission(Action.CLIENT_VIEW):
                return rx.redirect(f"{routes.CATALOG_CLIENTS_VIEW_ID}{storage_id}")
            return
        if self.has_permission(Action.STORAGE_VIEW):
            return rx.redirect(f"{routes.CATALOG_STORAGES_VIEW_ID}{storage_id}")

    @rx.event
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.CATALOG_PRODUCTS_EDIT_ID + str(self.item.id))

    @rx.event
    def open_delete_dialog(self):
        if not self.has_permission(Action.PRODUCTS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.item is None:
            return
        allowed, reason = ProductCatalogService().can_delete(self.item.id)
        self.delete_allowed = allowed
        self.delete_blocked_reason = reason
        self.delete_dialog_open = True

    @rx.event
    def set_delete_dialog_open(self, value: bool):
        self.delete_dialog_open = value

    @rx.event
    async def on_click_delete(self):
        if not self.has_permission(Action.PRODUCTS_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = ProductCatalogService().delete_one(self.item.id, actor)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час видалення сталася помилка.")
            return

        if ok:
            self.delete_dialog_open = False
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            list_state = await self.get_state(ListProductsState)
            list_state._reload_list()
            yield rx.toast.success("Товар видалено!")
            yield rx.redirect(routes.CATALOG_PRODUCTS)
        else:
            yield rx.toast.error("Помилка! Товар не знайдено.")
