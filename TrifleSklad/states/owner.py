from typing import List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType
from TrifleSklad.models import Owner
from TrifleSklad.movement.list_mixin import SCROLL_TOP_SCRIPT
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    OwnerRow,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.catalog_inspector_mixin import (
    CatalogInspectorMixin,
    measure_catalog_table_event,
)
from TrifleSklad.states.catalog_view_mixin import CatalogViewMixin


class ListOwnerState(CatalogInspectorMixin, AppState):
    HISTORY_TABLE = "owners"
    HISTORY_ACTION = Action.OWNERS_HISTORY
    HISTORY_DETAIL_ACTION = Action.OWNERS_HISTORY_DETAIL
    DEFAULT_SORT_SPECS = [("title", "asc")]
    DEFAULT_DRAWER_TAB = "units"

    in_progress: bool = True
    items: List[OwnerRow] = []
    search_str: str = ""
    chip_filter: str = "all"

    selected_item: Optional[OwnerRow] = None
    drawer_balance_mode: str = "positions"
    drawer_positions: List[BalancePositionRow] = []
    drawer_positions_has_more: bool = False
    drawer_positions_offset: int = 0
    drawer_units: List[UnitDetailRow] = []
    drawer_units_has_more: bool = False
    drawer_units_offset: int = 0
    drawer_units_search: str = ""
    drawer_breakdown: List[StorageBreakdownRow] = []

    @rx.var
    def is_drawer_positions_mode(self) -> bool:
        return self.drawer_balance_mode == "positions"

    @rx.var
    def drawer_balance_has_more(self) -> bool:
        if self.drawer_balance_mode == "positions":
            return self.drawer_positions_has_more
        return self.drawer_units_has_more

    @rx.var
    def can_view_storages(self) -> bool:
        return Action.STORAGE_VIEW in self.user_actions

    @rx.var
    def can_view_clients(self) -> bool:
        return Action.CLIENT_VIEW in self.user_actions

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(self.search_str.strip()) or self.chip_filter != "all"

    @rx.var
    def can_view_products(self) -> bool:
        return Action.PRODUCTS_VIEW in self.user_actions

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    @rx.var
    def drawer_title(self) -> str:
        return self.selected_item.title if self.selected_item is not None else ""

    @rx.var
    def drawer_subtitle(self) -> str:
        if self.selected_item is None:
            return ""
        return f"Позицій: {self.selected_item.catalog_positions_count} • Одиниць: {self.selected_item.units_count}"

    @rx.var
    def drawer_positions_count(self) -> int:
        return self.selected_item.catalog_positions_count if self.selected_item is not None else 0

    @rx.var
    def drawer_units_count(self) -> int:
        return self.selected_item.units_count if self.selected_item is not None else 0

    @rx.var
    def drawer_storages_count(self) -> int:
        return self.selected_item.storages_count if self.selected_item is not None else 0

    @rx.var
    def drawer_excluded_count(self) -> int:
        return self.selected_item.excluded_count if self.selected_item is not None else 0

    @rx.var
    def drawer_is_default(self) -> bool:
        return bool(self.selected_item.is_default) if self.selected_item is not None else False

    @rx.var
    def drawer_description(self) -> str:
        return (self.selected_item.description or "—") if self.selected_item is not None else "—"

    def _reload_list(self) -> None:
        self.total_count, self._all_pages, self.items = OwnerService().get_page_with_stats(
            search_str=self.search_str,
            chip_filter=self.chip_filter,
            sort_specs=self.sort_specs,
            page=self._current_page,
            limit=self._limit_items,
        )
        if self._current_page > self._all_pages:
            self._current_page = self._all_pages

    def _reset_drawer_payload(self) -> None:
        self.drawer_balance_mode = "positions"
        self.drawer_positions = []
        self.drawer_positions_has_more = False
        self.drawer_positions_offset = 0
        self.drawer_units = []
        self.drawer_units_has_more = False
        self.drawer_units_offset = 0
        self.drawer_units_search = ""
        self.drawer_breakdown = []
        self.history_entries = []
        self.history_has_more = False

    def _load_drawer_positions(self, *, reset: bool) -> None:
        if self.selected_id <= 0:
            return
        offset = 0 if reset else self.drawer_positions_offset
        rows, has_more = OwnerService().get_owner_positions(
            self.selected_id,
            search=self.drawer_units_search,
            limit=self.DRAWER_UNITS_LIMIT,
            offset=offset,
        )
        if reset:
            self.drawer_positions = rows
            self.drawer_positions_offset = len(rows)
        else:
            self.drawer_positions = self.drawer_positions + rows
            self.drawer_positions_offset = offset + len(rows)
        self.drawer_positions_has_more = has_more

    def _load_drawer_units(self, *, reset: bool) -> None:
        if self.selected_id <= 0:
            return
        offset = 0 if reset else self.drawer_units_offset
        rows, has_more = OwnerService().get_owner_units(
            self.selected_id,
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

    def _load_drawer_balance(self, *, reset: bool) -> None:
        if self.drawer_balance_mode == "positions":
            self._load_drawer_positions(reset=reset)
        else:
            self._load_drawer_units(reset=reset)

    def _load_drawer_tab(self, tab: str) -> None:
        if tab == "units":
            self._load_drawer_balance(reset=True)
        elif tab == "summary":
            self.drawer_breakdown = OwnerService().get_owner_storage_breakdown(self.selected_id)
        elif tab == "history":
            self._load_history(self.selected_id)

    def _check_can_delete(self, item_id: int) -> Tuple[bool, str]:
        return OwnerService().can_delete(item_id)

    def _execute_delete(self, item_id: int) -> bool:
        actor = self.user.login if self.user is not None else ""
        return OwnerService().delete_one(item_id, actor)

    async def _after_delete_refresh(self) -> None:
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.OWNERS_LIST)
        if guard is not None:
            yield guard
            return
        try:
            self.in_progress = True
            self._limit_items = self._resolve_initial_limit(
                SettingsService.get_int("default_page_size")
            )
            is_returning = self._consume_return_flag()
            if not is_returning:
                self._initialized = True
                self.sort_specs = [("title", "asc")]
                self.search_str = ""
                self.chip_filter = "all"
                self._current_page = 1
                self.is_drawer_open = False
                self.selected_id = 0
                self.selected_item = None
                self._loaded_drawer_tabs = []
                self._reset_drawer_payload()

            self._reload_list()

            if is_returning and self.is_drawer_open and self.selected_id > 0:
                matched = next((r for r in self.items if r.id == self.selected_id), None)
                if matched is not None:
                    self.selected_item = matched
                self._loaded_drawer_tabs = []
                self._load_drawer_tab(self.active_drawer_tab)
                self._loaded_drawer_tabs = [self.active_drawer_tab]

            self.in_progress = False
            yield measure_catalog_table_event(ListOwnerState.apply_viewport_page_size)
        except Exception:
            self.in_progress = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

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
    def reset_all_filters(self):
        self.search_str = ""
        self.chip_filter = "all"
        self.sort_specs = [("title", "asc")]
        self._current_page = 1
        self._reload_list()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def open_row_drawer(self, item_id: int):
        row = next((r for r in self.items if r.id == item_id), None)
        if row is not None:
            self.selected_item = row
        self._open_drawer_for(item_id, self.DEFAULT_DRAWER_TAB)

    @rx.event
    def set_drawer_balance_mode(self, value: str | list[str]):
        mode = value[0] if isinstance(value, list) else value
        if mode not in ("positions", "units") or mode == self.drawer_balance_mode:
            return
        self.drawer_balance_mode = mode
        self._load_drawer_balance(reset=True)

    @rx.event
    def set_drawer_units_search(self, value: str):
        self.drawer_units_search = value
        self._load_drawer_balance(reset=True)

    @rx.event
    def load_more_drawer_units(self):
        if self.drawer_balance_has_more:
            self._load_drawer_balance(reset=False)

    @rx.event
    def open_product_from_drawer(self, catalog_id: int):
        if not self.has_permission(Action.PRODUCTS_VIEW) or catalog_id <= 0:
            return
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

    @rx.event
    def open_unit_from_drawer(self, unit_id: int, catalog_id: int):
        if self.has_permission(Action.REPORTS_UNITS) and unit_id > 0:
            self._keep_drawer_on_return = True
            return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")
        if self.has_permission(Action.PRODUCTS_VIEW) and catalog_id > 0:
            self._keep_drawer_on_return = True
            return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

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
    def open_view_360(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_OWNERS_VIEW_ID}{item_id}")

    @rx.event
    def open_edit_form(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_OWNERS_EDIT_ID}{item_id}")

    @rx.event
    def request_delete_selected(self):
        if not self.has_permission(Action.OWNERS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.selected_item is None:
            return
        self._prepare_delete_dialog(self.selected_item.id, self.selected_item.title)

    @rx.event
    def on_click_add(self):
        self._keep_drawer_on_return = True
        return rx.redirect(routes.CATALOG_OWNERS_ADD)


class AddOwnerState(AppState):
    item: Owner = Owner()
    in_process: bool = False

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.OWNERS_CREATE)
        if guard is not None:
            yield guard
            return
        self.item = Owner()

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return self.item.description if self.item is not None and self.item.description is not None else ""

    @rx.var
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_is_default(self, value: bool):
        self.item.is_default = value

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.OWNERS_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Поле назви повинно бути заповненим!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = OwnerService().add_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Власника додано!")
            yield rx.redirect(routes.CATALOG_OWNERS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class EditOwnerState(AppState):
    item: Owner = Owner()
    in_process: bool = False

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.OWNERS_EDIT)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            item = OwnerService().get_by_id(int(id))
            if item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_OWNERS)
                yield rx.toast.error("Запис не було знайдено")
                return
            self.item = item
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
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_is_default(self, value: bool):
        self.item.is_default = value

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.OWNERS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Поле назви повинно бути заповненим!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = OwnerService().edit_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Власника змінено!")
            yield rx.redirect(routes.CATALOG_OWNERS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class ViewOwnerState(CatalogViewMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "owners"
    HISTORY_ACTION = Action.OWNERS_HISTORY
    HISTORY_DETAIL_ACTION = Action.OWNERS_HISTORY_DETAIL
    DEFAULT_TABLE_SORTS = {
        "positions": [("title", "asc")],
        "units": [("title", "asc")],
        "storages": [("storage_title", "asc")],
    }

    item: Optional[Owner] = None
    in_process: bool = True

    active_tab: str = "units"
    _loaded_tabs: List[str] = []

    stat_positions_count: int = 0
    stat_units_count: int = 0
    stat_storages_count: int = 0
    stat_excluded_count: int = 0

    balance_mode: str = "positions"
    position_rows: List[BalancePositionRow] = []
    positions_has_more: bool = False
    positions_offset: int = 0
    unit_rows: List[UnitDetailRow] = []
    units_has_more: bool = False
    units_offset: int = 0
    units_search: str = ""
    breakdown_rows: List[StorageBreakdownRow] = []

    delete_dialog_open: bool = False
    delete_allowed: bool = False
    delete_blocked_reason: str = ""

    @rx.var
    def is_positions_mode(self) -> bool:
        return self.balance_mode == "positions"

    @rx.var
    def balance_has_more(self) -> bool:
        if self.balance_mode == "positions":
            return self.positions_has_more
        return self.units_has_more

    @rx.var
    def can_view_storages(self) -> bool:
        return Action.STORAGE_VIEW in self.user_actions

    @rx.var
    def can_view_clients(self) -> bool:
        return Action.CLIENT_VIEW in self.user_actions

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return (self.item.description or "—") if self.item is not None else "—"

    @rx.var
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.var
    def can_view_products(self) -> bool:
        return Action.PRODUCTS_VIEW in self.user_actions

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    def _load_positions(self, *, reset: bool) -> None:
        if self.item is None:
            return
        offset = 0 if reset else self.positions_offset
        rows, has_more = OwnerService().get_owner_positions(
            self.item.id,
            storage_types=self.selected_storage_types,
            search=self.units_search,
            sort_specs=self._get_table_sort("positions"),
            limit=50,
            offset=offset,
        )
        if reset:
            self.position_rows = rows
            self.positions_offset = len(rows)
        else:
            self.position_rows = self.position_rows + rows
            self.positions_offset = offset + len(rows)
        self.positions_has_more = has_more

    def _load_units(self, *, reset: bool) -> None:
        if self.item is None:
            return
        offset = 0 if reset else self.units_offset
        rows, has_more = OwnerService().get_owner_units(
            self.item.id,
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

    def _load_balance(self, *, reset: bool) -> None:
        if self.balance_mode == "positions":
            self._load_positions(reset=reset)
        else:
            self._load_units(reset=reset)

    def _load_storages_breakdown(self) -> None:
        if self.item is None:
            return
        self.breakdown_rows = OwnerService().get_owner_storage_breakdown(
            self.item.id,
            storage_types=self.selected_storage_types,
            sort_specs=self._get_table_sort("storages"),
        )

    def _on_table_sort_changed(self, table_key: str) -> None:
        if table_key == "positions":
            self._load_positions(reset=True)
        elif table_key == "units":
            self._load_units(reset=True)
        elif table_key == "storages":
            self._load_storages_breakdown()

    def _on_storage_types_changed(self) -> None:
        if self.item is None:
            return
        other = "storages" if self.active_tab == "units" else "units"
        self._loaded_tabs = [t for t in self._loaded_tabs if t != other]
        if self.active_tab == "units":
            self._load_balance(reset=True)
            if "units" not in self._loaded_tabs:
                self._loaded_tabs = self._loaded_tabs + ["units"]
        else:
            self._load_storages_breakdown()
            if "storages" not in self._loaded_tabs:
                self._loaded_tabs = self._loaded_tabs + ["storages"]

    def _ensure_tab_loaded(self, tab: str) -> None:
        if self.item is None or tab in self._loaded_tabs:
            return
        if tab == "units":
            self._load_balance(reset=True)
        elif tab == "storages":
            self._load_storages_breakdown()
        elif tab == "history":
            self._load_history(self.item.id)
        self._loaded_tabs = self._loaded_tabs + [tab]

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.OWNERS_VIEW)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            svc = OwnerService()
            self.item = svc.get_by_id(int(id))
            if self.item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_OWNERS)
                yield rx.toast.error("Запис не було знайдено")
                return

            self.active_tab = "units"
            self.balance_mode = "positions"
            self._loaded_tabs = []
            self._reset_view_filters_and_sorts()
            self.units_search = ""
            self.position_rows = []
            self.positions_has_more = False
            self.positions_offset = 0
            self.unit_rows = []
            self.units_has_more = False
            self.units_offset = 0
            self.breakdown_rows = []
            self.history_entries = []
            self.history_has_more = False

            (
                self.stat_positions_count,
                self.stat_units_count,
                self.stat_storages_count,
                self.stat_excluded_count,
            ) = svc.get_owner_summary_stats(self.item.id)
            self._ensure_tab_loaded("units")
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
    def set_balance_mode(self, value: str | list[str]):
        mode = value[0] if isinstance(value, list) else value
        if mode not in ("positions", "units") or mode == self.balance_mode:
            return
        self.balance_mode = mode
        self._load_balance(reset=True)

    @rx.event
    def set_units_search(self, value: str):
        self.units_search = value
        self._load_balance(reset=True)

    @rx.event
    def load_more_units(self):
        if self.balance_has_more:
            self._load_balance(reset=False)

    @rx.event
    def open_product_row(self, catalog_id: int):
        if not self.has_permission(Action.PRODUCTS_VIEW) or catalog_id <= 0:
            return
        return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

    @rx.event
    def open_unit_row(self, unit_id: int, catalog_id: int):
        if self.has_permission(Action.REPORTS_UNITS) and unit_id > 0:
            return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")
        if self.has_permission(Action.PRODUCTS_VIEW) and catalog_id > 0:
            return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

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
        return rx.redirect(routes.CATALOG_OWNERS_EDIT_ID + str(self.item.id))

    @rx.event
    def open_delete_dialog(self):
        if not self.has_permission(Action.OWNERS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.item is None:
            return
        allowed, reason = OwnerService().can_delete(self.item.id)
        self.delete_allowed = allowed
        self.delete_blocked_reason = reason
        self.delete_dialog_open = True

    @rx.event
    def set_delete_dialog_open(self, value: bool):
        self.delete_dialog_open = value

    @rx.event
    async def on_click_delete(self):
        if not self.has_permission(Action.OWNERS_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = OwnerService().delete_one(self.item.id, actor)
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
            list_state = await self.get_state(ListOwnerState)
            list_state._reload_list()
            yield rx.toast.success("Власника видалено!")
            yield rx.redirect(routes.CATALOG_OWNERS)
        else:
            yield rx.toast.error("Помилка! Власника не знайдено.")
