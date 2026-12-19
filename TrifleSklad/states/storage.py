from typing import List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType, storage_type_list
from TrifleSklad.models import Storage
from TrifleSklad.movement.list_mixin import SCROLL_TOP_SCRIPT
from TrifleSklad.services.catalog_dto import StorageRow
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.services.worker import WorkerService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.catalog_inspector_mixin import (
    CatalogInspectorMixin,
    measure_catalog_table_event,
)
from TrifleSklad.states.catalog_view_mixin import CatalogViewMixin
from TrifleSklad.states.lookup_mixin import LookupMixin
from TrifleSklad.states.storage_inspector_mixin import StorageInspectorMixin

_NON_CLIENT_STORAGE_TYPES = [t for t in storage_type_list if t != StorageType.CLIENT]


class ListStorageState(StorageInspectorMixin, CatalogInspectorMixin, AppState):
    HISTORY_TABLE = "storage"
    HISTORY_ACTION = Action.STORAGE_HISTORY
    HISTORY_DETAIL_ACTION = Action.STORAGE_HISTORY_DETAIL
    DEFAULT_SORT_SPECS = [("title", "asc")]
    DEFAULT_DRAWER_TAB = "units"

    in_progress: bool = True
    items: List[StorageRow] = []
    search_str: str = ""
    chip_filter: str = "all"
    selected_item: Optional[StorageRow] = None

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(self.search_str.strip()) or self.chip_filter != "all"

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    @rx.var
    def can_view_products(self) -> bool:
        return Action.PRODUCTS_VIEW in self.user_actions

    @rx.var
    def drawer_title(self) -> str:
        return self.selected_item.title if self.selected_item is not None else ""

    @rx.var
    def drawer_subtitle(self) -> str:
        if self.selected_item is None:
            return ""
        addr = self.selected_item.address or "Адресу не вказано"
        return f"{self.selected_item.type_label} • {addr}"

    @rx.var
    def drawer_type_label(self) -> str:
        return self.selected_item.type_label if self.selected_item is not None else "—"

    @rx.var
    def drawer_address(self) -> str:
        return (self.selected_item.address or "—") if self.selected_item is not None else "—"

    @rx.var
    def drawer_responsible(self) -> str:
        return self.selected_item.responsible_fio if self.selected_item is not None else "—"

    @rx.var
    def drawer_description(self) -> str:
        return (self.selected_item.description or "—") if self.selected_item is not None else "—"

    @rx.var
    def drawer_is_default(self) -> bool:
        return bool(self.selected_item.is_default) if self.selected_item is not None else False

    def _reload_list(self) -> None:
        self.total_count, self._all_pages, self.items = StorageService().get_storage_page(
            type_in=_NON_CLIENT_STORAGE_TYPES,
            search_str=self.search_str,
            chip_filter=self.chip_filter,
            sort_specs=self.sort_specs,
            page=self._current_page,
            limit=self._limit_items,
        )
        if self._current_page > self._all_pages:
            self._current_page = self._all_pages

    def _reset_drawer_payload(self) -> None:
        self._reset_storage_inspector()
        self.history_entries = []
        self.history_has_more = False

    def _load_drawer_tab(self, tab: str) -> None:
        if tab == "units":
            self._load_storage_balance(
                self.selected_id,
                is_client=False,
                reset=True,
                limit=self.DRAWER_UNITS_LIMIT,
            )
        elif tab == "summary":
            self._load_storage_summary(self.selected_id)
        elif tab == "movements":
            self._load_storage_movements_list(self.selected_id, limit=20)
        elif tab == "history":
            self._load_history(self.selected_id)

    def _check_can_delete(self, item_id: int) -> Tuple[bool, str]:
        return StorageService().can_delete(item_id)

    def _execute_delete(self, item_id: int) -> bool:
        actor = self.user.login if self.user is not None else ""
        return StorageService().delete_one(item_id, actor)

    async def _after_delete_refresh(self) -> None:
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.STORAGE_LIST)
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
            yield measure_catalog_table_event(ListStorageState.apply_viewport_page_size)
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
    def set_insp_balance_mode(self, value: str | list[str]):
        mode = value[0] if isinstance(value, list) else value
        if mode not in ("positions", "units") or mode == self.insp_balance_mode:
            return
        self.insp_balance_mode = mode
        self._load_storage_balance(
            self.selected_id,
            is_client=False,
            reset=True,
            limit=self.DRAWER_UNITS_LIMIT,
        )

    @rx.event
    def set_insp_units_search(self, value: str):
        self.insp_units_search = value
        self._load_storage_balance(
            self.selected_id,
            is_client=False,
            reset=True,
            limit=self.DRAWER_UNITS_LIMIT,
        )

    @rx.event
    def load_more_insp_units(self):
        if self.insp_balance_has_more:
            self._load_storage_balance(
                self.selected_id,
                is_client=False,
                reset=False,
                limit=self.DRAWER_UNITS_LIMIT,
            )

    @rx.event
    def open_product_row(self, catalog_id: int):
        if not self.has_permission(Action.PRODUCTS_VIEW) or catalog_id <= 0:
            return
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

    @rx.event
    def open_unit_row(self, unit_id: int, catalog_id: int):
        if self.has_permission(Action.REPORTS_UNITS) and unit_id > 0:
            self._keep_drawer_on_return = True
            return rx.redirect(f"{routes.REPORTS_UNITS_VIEW_ID}{unit_id}")
        if self.has_permission(Action.PRODUCTS_VIEW) and catalog_id > 0:
            self._keep_drawer_on_return = True
            return rx.redirect(f"{routes.CATALOG_PRODUCTS_VIEW_ID}{catalog_id}")

    @rx.event
    def open_movement_row(self, url: str):
        if not url:
            return
        self._keep_drawer_on_return = True
        return rx.redirect(url)

    @rx.event
    def open_view_360(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_STORAGES_VIEW_ID}{item_id}")

    @rx.event
    def open_edit_form(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_STORAGES_EDIT_ID}{item_id}")

    @rx.event
    def request_delete_selected(self):
        if not self.has_permission(Action.STORAGE_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.selected_item is None:
            return
        self._prepare_delete_dialog(self.selected_item.id, self.selected_item.title)

    @rx.event
    def on_click_add(self):
        self._keep_drawer_on_return = True
        return rx.redirect(routes.CATALOG_STORAGES_ADD)


class AddStorageState(LookupMixin, AppState):
    item: Storage = Storage(type=0, title="")
    in_process: bool = False

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.STORAGE_CREATE)
        if guard is not None:
            yield guard
            return
        self.item = Storage(type=0, title="")
        self.lookup_init_slot("responsible", "worker", selected_id="")

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "responsible":
            self.item.id_responsible = int(item_id) if item_id.isdigit() else 0

    @rx.var
    def storage_type_id(self) -> str:
        return str(self.item.type) if self.item is not None and self.item.type else ""

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return self.item.description if self.item is not None and self.item.description is not None else ""

    @rx.var
    def address(self) -> str:
        return self.item.address if self.item is not None and self.item.address is not None else ""

    @rx.var
    def id_responsible(self) -> str:
        return str(self.item.id_responsible) if self.item is not None and self.item.id_responsible is not None else ""

    @rx.var
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.event
    def set_storage_type_id(self, value: str):
        self.item.type = int(value) if value.isdigit() else 0

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_address(self, value: str):
        self.item.address = value if value != "" else ""

    @rx.event
    def set_id_responsible(self, value: str):
        self.item.id_responsible = int(value) if value.isdigit() else 0

    @rx.event
    def set_is_default(self, value: bool):
        self.item.is_default = value

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.STORAGE_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Вкажіть назву!")
            return
        if not self.item.type or self.item.type <= 0:
            yield rx.toast.warning("Оберіть тип!")
            return
        if not self.item.id_responsible or WorkerService().get_by_id(int(self.item.id_responsible)) is None:
            yield rx.toast.warning("Відповідальний вказаний некоректно!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = StorageService().add_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Об'єкт успішно додано!")
            yield rx.redirect(routes.CATALOG_STORAGES_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class EditStorageState(LookupMixin, AppState):
    item: Storage = Storage(type=0, title="")
    in_process: bool = False

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.STORAGE_EDIT)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            item = StorageService().get_by_id(int(id))
            if item is None or item.type == StorageType.CLIENT:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_STORAGES)
                yield rx.toast.error("Запис не було знайдено")
                return
            self.item = item
            self.lookup_init_slot("responsible", "worker", selected_id=self.id_responsible)
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "responsible":
            self.item.id_responsible = int(item_id) if item_id.isdigit() else 0

    @rx.var
    def storage_type_id(self) -> str:
        return str(self.item.type) if self.item is not None and self.item.type else ""

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return self.item.description if self.item is not None and self.item.description is not None else ""

    @rx.var
    def address(self) -> str:
        return self.item.address if self.item is not None and self.item.address is not None else ""

    @rx.var
    def id_responsible(self) -> str:
        return str(self.item.id_responsible) if self.item is not None and self.item.id_responsible is not None else ""

    @rx.var
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.event
    def set_storage_type_id(self, value: str):
        self.item.type = int(value) if value.isdigit() else 0

    @rx.event
    def set_title(self, value: str):
        self.item.title = value

    @rx.event
    def set_description(self, value: str):
        self.item.description = value if value != "" else None

    @rx.event
    def set_address(self, value: str):
        self.item.address = value if value != "" else ""

    @rx.event
    def set_id_responsible(self, value: str):
        self.item.id_responsible = int(value) if value.isdigit() else 0

    @rx.event
    def set_is_default(self, value: bool):
        self.item.is_default = value

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.STORAGE_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Вкажіть назву!")
            return
        if not self.item.type or self.item.type <= 0:
            yield rx.toast.warning("Оберіть тип!")
            return
        if not self.item.id_responsible or WorkerService().get_by_id(int(self.item.id_responsible)) is None:
            yield rx.toast.warning("Відповідальний вказаний некоректно!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = StorageService().edit_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Об'єкт успішно змінено!")
            yield rx.redirect(routes.CATALOG_STORAGES_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class ViewStorageState(CatalogViewMixin, StorageInspectorMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "storage"
    HISTORY_ACTION = Action.STORAGE_HISTORY
    HISTORY_DETAIL_ACTION = Action.STORAGE_HISTORY_DETAIL
    DEFAULT_TABLE_SORTS = {
        "positions": [("title", "asc")],
        "units": [("title", "asc")],
        "movements": [("date", "desc")],
    }

    item: Optional[Storage] = None
    in_process: bool = True

    active_tab: str = "units"
    _loaded_tabs: List[str] = []

    delete_dialog_open: bool = False
    delete_allowed: bool = False
    delete_blocked_reason: str = ""

    @rx.var
    def storage_type(self) -> str:
        return storage_type_list.get(self.item.type, "—") if self.item is not None else ""

    @rx.var
    def title(self) -> str:
        return self.item.title if self.item is not None and self.item.title is not None else ""

    @rx.var
    def description(self) -> str:
        return (self.item.description or "—") if self.item is not None else "—"

    @rx.var
    def address(self) -> str:
        return (self.item.address or "—") if self.item is not None else "—"

    @rx.var
    def responsible(self) -> str:
        return self.item.responsible.fio if self.item is not None and self.item.responsible is not None else "—"

    @rx.var
    def is_default(self) -> bool:
        return bool(self.item.is_default) if self.item is not None else False

    @rx.var
    def can_view_units_report(self) -> bool:
        return Action.REPORTS_UNITS in self.user_actions

    @rx.var
    def can_view_products(self) -> bool:
        return Action.PRODUCTS_VIEW in self.user_actions

    def _load_balance(self, *, reset: bool) -> None:
        if self.item is None:
            return
        self._load_storage_balance(
            self.item.id,
            is_client=False,
            reset=reset,
            limit=50,
            positions_sort=self._get_table_sort("positions"),
            units_sort=self._get_table_sort("units"),
        )

    def _load_movements(self, *, reset: bool) -> None:
        if self.item is None:
            return
        self._load_storage_movements_page(
            self.item.id,
            only_client_issues=False,
            movement_types=self.selected_movement_types or None,
            sort_specs=self._get_table_sort("movements"),
            reset=reset,
            limit=50,
        )

    def _on_table_sort_changed(self, table_key: str) -> None:
        if table_key == "positions":
            self._load_storage_positions_page(
                self.item.id,
                reset=True,
                limit=50,
                sort_specs=self._get_table_sort("positions"),
            ) if self.item is not None else None
        elif table_key == "units":
            self._load_storage_units_page(
                self.item.id,
                is_client=False,
                reset=True,
                limit=50,
                sort_specs=self._get_table_sort("units"),
            ) if self.item is not None else None
        elif table_key == "movements":
            self._load_movements(reset=True)

    def _on_movement_types_changed(self) -> None:
        self._load_movements(reset=True)

    def _ensure_tab_loaded(self, tab: str) -> None:
        if self.item is None or tab in self._loaded_tabs:
            return
        if tab == "units":
            self._load_balance(reset=True)
        elif tab == "movements":
            self._load_movements(reset=True)
        elif tab == "history":
            self._load_history(self.item.id)
        self._loaded_tabs = self._loaded_tabs + [tab]

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.STORAGE_VIEW)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            self.item = StorageService().get_by_id(int(id))
            if self.item is None or self.item.type == StorageType.CLIENT:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_STORAGES)
                yield rx.toast.error("Запис не було знайдено")
                return

            self.active_tab = "units"
            self._loaded_tabs = []
            self._reset_storage_inspector()
            self._reset_view_filters_and_sorts()
            self.history_entries = []
            self.history_has_more = False

            self._load_storage_summary(self.item.id)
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
    def set_insp_balance_mode(self, value: str | list[str]):
        if self.item is None:
            return
        mode = value[0] if isinstance(value, list) else value
        if mode not in ("positions", "units") or mode == self.insp_balance_mode:
            return
        self.insp_balance_mode = mode
        self._load_balance(reset=True)

    @rx.event
    def set_insp_units_search(self, value: str):
        if self.item is None:
            return
        self.insp_units_search = value
        self._load_balance(reset=True)

    @rx.event
    def load_more_insp_units(self):
        if self.item is not None and self.insp_balance_has_more:
            self._load_balance(reset=False)

    @rx.event
    def load_more_movements(self):
        if self.item is not None and self.insp_movements_has_more:
            self._load_movements(reset=False)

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
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.CATALOG_STORAGES_EDIT_ID + str(self.item.id))

    @rx.event
    def open_delete_dialog(self):
        if not self.has_permission(Action.STORAGE_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.item is None:
            return
        allowed, reason = StorageService().can_delete(self.item.id)
        self.delete_allowed = allowed
        self.delete_blocked_reason = reason
        self.delete_dialog_open = True

    @rx.event
    def set_delete_dialog_open(self, value: bool):
        self.delete_dialog_open = value

    @rx.event
    async def on_click_delete(self):
        if not self.has_permission(Action.STORAGE_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = StorageService().delete_one(self.item.id, actor)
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
            list_state = await self.get_state(ListStorageState)
            list_state._reload_list()
            yield rx.toast.success("Об'єкт видалено!")
            yield rx.redirect(routes.CATALOG_STORAGES)
        else:
            yield rx.toast.error("Помилка! Об'єкт не знайдено.")
