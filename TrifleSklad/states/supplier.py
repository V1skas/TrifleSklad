from typing import List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.models import Supplier
from TrifleSklad.movement.list_mixin import SCROLL_TOP_SCRIPT
from TrifleSklad.services.catalog_dto import SupplierAdmissionRow, SupplierRow
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.services.supplier import SupplierService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.catalog_inspector_mixin import (
    CatalogInspectorMixin,
    measure_catalog_table_event,
)
from TrifleSklad.states.catalog_view_mixin import CatalogViewMixin


class ListSupplierState(CatalogInspectorMixin, AppState):
    HISTORY_TABLE = "suppliers"
    HISTORY_ACTION = Action.SUPPLIERS_HISTORY
    HISTORY_DETAIL_ACTION = Action.SUPPLIERS_HISTORY_DETAIL
    DEFAULT_SORT_SPECS = [("title", "asc")]
    DEFAULT_DRAWER_TAB = "admissions"

    in_progress: bool = True
    items: List[SupplierRow] = []
    search_str: str = ""
    chip_filter: str = "all"

    selected_item: Optional[SupplierRow] = None
    drawer_admissions: List[SupplierAdmissionRow] = []

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(self.search_str.strip()) or self.chip_filter != "all"

    @rx.var
    def can_view_admissions(self) -> bool:
        return Action.ADMISSIONS_VIEW in self.user_actions

    @rx.var
    def drawer_title(self) -> str:
        return self.selected_item.title if self.selected_item is not None else ""

    @rx.var
    def drawer_subtitle(self) -> str:
        if self.selected_item is None:
            return ""
        edrpou = self.selected_item.edrpou or "без ЄДРПОУ"
        return f"ЄДРПОУ: {edrpou} • постачань: {self.selected_item.admissions_count}"

    @rx.var
    def drawer_edrpou(self) -> str:
        return self.selected_item.edrpou if self.selected_item is not None else ""

    @rx.var
    def drawer_contact_person(self) -> str:
        return self.selected_item.contact_person if self.selected_item is not None else ""

    @rx.var
    def drawer_contact_phone(self) -> str:
        return self.selected_item.contact_phone if self.selected_item is not None else ""

    @rx.var
    def drawer_email(self) -> str:
        return self.selected_item.email if self.selected_item is not None else ""

    @rx.var
    def drawer_address(self) -> str:
        return self.selected_item.address if self.selected_item is not None else ""

    @rx.var
    def drawer_description(self) -> str:
        return (self.selected_item.description or "—") if self.selected_item is not None else "—"

    def _reload_list(self) -> None:
        self.total_count, self._all_pages, self.items = SupplierService().get_page_with_stats(
            search_str=self.search_str,
            chip_filter=self.chip_filter,
            sort_specs=self.sort_specs,
            page=self._current_page,
            limit=self._limit_items,
        )
        if self._current_page > self._all_pages:
            self._current_page = self._all_pages

    def _reset_drawer_payload(self) -> None:
        self.drawer_admissions = []
        self.history_entries = []
        self.history_has_more = False

    def _load_drawer_tab(self, tab: str) -> None:
        if tab == "admissions":
            self.drawer_admissions = SupplierService().get_supplier_admissions(
                self.selected_id, limit=30
            )
        elif tab == "history":
            self._load_history(self.selected_id)

    def _check_can_delete(self, item_id: int) -> Tuple[bool, str]:
        return SupplierService().can_delete(item_id)

    def _execute_delete(self, item_id: int) -> bool:
        actor = self.user.login if self.user is not None else ""
        return SupplierService().delete_one(item_id, actor)

    async def _after_delete_refresh(self) -> None:
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.SUPPLIERS_LIST)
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
            yield measure_catalog_table_event(ListSupplierState.apply_viewport_page_size)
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
    def open_view_360(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_SUPPLIERS_VIEW_ID}{item_id}")

    @rx.event
    def open_admission_from_drawer(self, url: str):
        if not url or not self.has_permission(Action.ADMISSIONS_VIEW):
            return
        self._keep_drawer_on_return = True
        return rx.redirect(url)

    @rx.event
    def open_edit_form(self, item_id: int):
        self._keep_drawer_on_return = True
        return rx.redirect(f"{routes.CATALOG_SUPPLIERS_EDIT_ID}{item_id}")

    @rx.event
    def request_delete_selected(self):
        if not self.has_permission(Action.SUPPLIERS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.selected_item is None:
            return
        self._prepare_delete_dialog(self.selected_item.id, self.selected_item.title)

    @rx.event
    def on_click_add(self):
        self._keep_drawer_on_return = True
        return rx.redirect(routes.CATALOG_SUPPLIERS_ADD)


class AddSupplierState(AppState):
    item: Supplier = Supplier()
    in_process: bool = False

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.SUPPLIERS_CREATE)
        if guard is not None:
            yield guard
            return
        self.item = Supplier()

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
    def email(self) -> str:
        return self.item.email if self.item is not None and self.item.email is not None else ""

    @rx.var
    def contact_person(self) -> str:
        return self.item.contact_person if self.item is not None and self.item.contact_person is not None else ""

    @rx.var
    def contact_phone(self) -> str:
        return self.item.contact_phone if self.item is not None and self.item.contact_phone is not None else ""

    @rx.var
    def edrpou(self) -> str:
        return self.item.edrpou if self.item is not None and self.item.edrpou is not None else ""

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
    def set_email(self, value: str):
        self.item.email = value if value != "" else ""

    @rx.event
    def set_contact_person(self, value: str):
        self.item.contact_person = value if value != "" else ""

    @rx.event
    def set_contact_phone(self, value: str):
        self.item.contact_phone = value if value != "" else ""

    @rx.event
    def set_edrpou(self, value: str):
        self.item.edrpou = value if value != "" else ""

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.SUPPLIERS_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Поле назви повинно бути заповненим!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = SupplierService().add_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Постачальника додано!")
            yield rx.redirect(routes.CATALOG_SUPPLIERS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class EditSupplierState(AppState):
    item: Supplier = Supplier()
    in_process: bool = False

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.SUPPLIERS_EDIT)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            item = SupplierService().get_by_id(int(id))
            if item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_SUPPLIERS)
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
    def address(self) -> str:
        return self.item.address if self.item is not None and self.item.address is not None else ""

    @rx.var
    def email(self) -> str:
        return self.item.email if self.item is not None and self.item.email is not None else ""

    @rx.var
    def contact_person(self) -> str:
        return self.item.contact_person if self.item is not None and self.item.contact_person is not None else ""

    @rx.var
    def contact_phone(self) -> str:
        return self.item.contact_phone if self.item is not None and self.item.contact_phone is not None else ""

    @rx.var
    def edrpou(self) -> str:
        return self.item.edrpou if self.item is not None and self.item.edrpou is not None else ""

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
    def set_email(self, value: str):
        self.item.email = value if value != "" else ""

    @rx.event
    def set_contact_person(self, value: str):
        self.item.contact_person = value if value != "" else ""

    @rx.event
    def set_contact_phone(self, value: str):
        self.item.contact_phone = value if value != "" else ""

    @rx.event
    def set_edrpou(self, value: str):
        self.item.edrpou = value if value != "" else ""

    @rx.event
    async def on_save(self):
        if not self.has_permission(Action.SUPPLIERS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if not self.item.title:
            yield rx.toast.warning("Поле назви повинно бути заповненим!")
            return
        try:
            actor = self.user.login if self.user is not None else ""
            self.item = SupplierService().edit_one(self.item, actor)
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Інформація про постачальника змінена!")
            yield rx.redirect(routes.CATALOG_SUPPLIERS_VIEW_ID + str(self.item.id), replace=True)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
        except Exception:
            yield rx.toast.error("Під час виконання запиту трапилась помилка. Спробуйте ще раз.")


class ViewSupplierState(CatalogViewMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "suppliers"
    HISTORY_ACTION = Action.SUPPLIERS_HISTORY
    HISTORY_DETAIL_ACTION = Action.SUPPLIERS_HISTORY_DETAIL
    DEFAULT_TABLE_SORTS = {"admissions": [("date", "desc")]}

    item: Optional[Supplier] = None
    in_process: bool = True

    active_tab: str = "admissions"
    _loaded_tabs: List[str] = []

    stat_admissions_count: int = 0
    stat_total_sum_label: str = "0.00"
    stat_last_date: str = "—"
    admission_rows: List[SupplierAdmissionRow] = []
    admissions_has_more: bool = False
    admissions_offset: int = 0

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
    def address(self) -> str:
        return self.item.address if self.item is not None and self.item.address is not None else ""

    @rx.var
    def email(self) -> str:
        return self.item.email if self.item is not None and self.item.email is not None else ""

    @rx.var
    def contact_person(self) -> str:
        return self.item.contact_person if self.item is not None and self.item.contact_person is not None else ""

    @rx.var
    def contact_phone(self) -> str:
        return self.item.contact_phone if self.item is not None and self.item.contact_phone is not None else ""

    @rx.var
    def edrpou(self) -> str:
        return self.item.edrpou if self.item is not None and self.item.edrpou is not None else ""

    @rx.var
    def can_view_admissions(self) -> bool:
        return Action.ADMISSIONS_VIEW in self.user_actions

    def _load_admissions(self, *, reset: bool) -> None:
        if self.item is None:
            return
        offset = 0 if reset else self.admissions_offset
        rows, has_more = SupplierService().get_supplier_admissions_page(
            self.item.id,
            sort_specs=self._get_table_sort("admissions"),
            limit=50,
            offset=offset,
        )
        if reset:
            self.admission_rows = rows
            self.admissions_offset = len(rows)
        else:
            self.admission_rows = self.admission_rows + rows
            self.admissions_offset = offset + len(rows)
        self.admissions_has_more = has_more

    def _on_table_sort_changed(self, table_key: str) -> None:
        if table_key == "admissions":
            self._load_admissions(reset=True)

    def _ensure_tab_loaded(self, tab: str) -> None:
        if self.item is None or tab in self._loaded_tabs:
            return
        if tab == "admissions":
            self._load_admissions(reset=True)
        elif tab == "history":
            self._load_history(self.item.id)
        self._loaded_tabs = self._loaded_tabs + [tab]

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.SUPPLIERS_VIEW)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            svc = SupplierService()
            self.item = svc.get_by_id(int(id))
            if self.item is None:
                self.in_process = False
                yield rx.redirect(routes.CATALOG_SUPPLIERS)
                yield rx.toast.error("Запис не було знайдено")
                return

            self.active_tab = "admissions"
            self._loaded_tabs = []
            self._reset_view_filters_and_sorts()
            self.admission_rows = []
            self.admissions_has_more = False
            self.admissions_offset = 0
            self.history_entries = []
            self.history_has_more = False

            (
                self.stat_admissions_count,
                self.stat_total_sum_label,
                self.stat_last_date,
            ) = svc.get_supplier_summary_stats(self.item.id)
            self._ensure_tab_loaded("admissions")
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.event
    def load_more_admissions(self):
        if self.admissions_has_more:
            self._load_admissions(reset=False)

    @rx.event
    def set_active_tab(self, tab: str):
        if not tab:
            return
        self.active_tab = tab
        self._ensure_tab_loaded(tab)

    @rx.event
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.CATALOG_SUPPLIERS_EDIT_ID + str(self.item.id))

    @rx.event
    def open_delete_dialog(self):
        if not self.has_permission(Action.SUPPLIERS_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.item is None:
            return
        allowed, reason = SupplierService().can_delete(self.item.id)
        self.delete_allowed = allowed
        self.delete_blocked_reason = reason
        self.delete_dialog_open = True

    @rx.event
    def set_delete_dialog_open(self, value: bool):
        self.delete_dialog_open = value

    @rx.event
    async def on_click_delete(self):
        if not self.has_permission(Action.SUPPLIERS_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = SupplierService().delete_one(self.item.id, actor)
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
            list_state = await self.get_state(ListSupplierState)
            list_state._reload_list()
            yield rx.toast.success("Постачальника видалено!")
            yield rx.redirect(routes.CATALOG_SUPPLIERS)
        else:
            yield rx.toast.error("Помилка! Постачальника не знайдено.")
