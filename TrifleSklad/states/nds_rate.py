from typing import List, Optional

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import format_amount
from TrifleSklad.models import NDSRate
from TrifleSklad.services.catalog_dto import NdsRateRow
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.nds_rate import NdsRateService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin


def _parse_rate(value: str) -> Optional[float]:
    raw = value.strip().replace(",", ".")
    if raw == "":
        return 0.0
    try:
        parsed = float(raw)
    except ValueError:
        return None
    if parsed < 0:
        return None
    return parsed


class ListNdsRateState(AuditHistoryMixin, AppState):
    HISTORY_TABLE = "nds_rates"
    HISTORY_ACTION = Action.NDS_RATES_HISTORY
    HISTORY_DETAIL_ACTION = Action.NDS_RATES_HISTORY_DETAIL

    items: List[NdsRateRow] = []
    in_progress: bool = True

    # Модалка створення / редагування
    form_open: bool = False
    form_mode: str = "add"
    form_id: int = 0
    form_title: str = ""
    form_rate_input: str = "0"
    form_description: str = ""
    form_is_default: bool = False

    # Модалка історії змін
    history_open: bool = False
    history_title: str = ""

    # Діалог безпечного видалення
    delete_open: bool = False
    delete_id: int = 0
    delete_title: str = ""
    delete_allowed: bool = False
    delete_reason: str = ""

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def can_click_row(self) -> bool:
        return (
            Action.NDS_RATES_EDIT in self.user_actions
            or Action.NDS_RATES_HISTORY in self.user_actions
        )

    def _reload_list(self) -> None:
        self.items = NdsRateService().get_list_with_stats()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.NDS_RATES_LIST)
        if guard is not None:
            yield guard
            return
        try:
            self.in_progress = True
            self._reload_list()
            self.in_progress = False
        except Exception:
            self.in_progress = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.event
    def open_add_modal(self):
        if not self.has_permission(Action.NDS_RATES_CREATE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        self.form_mode = "add"
        self.form_id = 0
        self.form_title = ""
        self.form_rate_input = "0"
        self.form_description = ""
        self.form_is_default = False
        self.form_open = True

    def _open_edit_modal_sync(self, item_id: int):
        row = next((r for r in self.items if r.id == item_id), None)
        if row is None:
            item = NdsRateService().get_by_id(item_id)
            if item is None:
                return rx.toast.error("Запис не знайдено!")
            self.form_title = item.title or ""
            self.form_rate_input = format_amount(item.rate)
            self.form_description = item.description or ""
            self.form_is_default = bool(item.is_default)
        else:
            self.form_title = row.title
            self.form_rate_input = row.rate_label
            self.form_description = row.description
            self.form_is_default = row.is_default
        self.form_mode = "edit"
        self.form_id = item_id
        self.form_open = True
        return None

    def _open_history_modal_sync(self, item_id: int, title: str):
        self.history_title = title
        self._load_history(item_id)
        self.history_open = True

    @rx.event
    def open_edit_modal(self, item_id: int):
        if not self.has_permission(Action.NDS_RATES_EDIT):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        return self._open_edit_modal_sync(item_id)

    @rx.event
    def on_row_click(self, item_id: int, title: str):
        if self.has_permission(Action.NDS_RATES_EDIT):
            return self._open_edit_modal_sync(item_id)
        if self.has_permission(Action.NDS_RATES_HISTORY):
            self._open_history_modal_sync(item_id, title)

    @rx.event
    def set_form_open(self, value: bool):
        self.form_open = value

    @rx.event
    def set_form_title(self, value: str):
        self.form_title = value

    @rx.event
    def set_form_rate_input(self, value: str):
        self.form_rate_input = value

    @rx.event
    def set_form_description(self, value: str):
        self.form_description = value

    @rx.event
    def set_form_is_default(self, value: bool):
        self.form_is_default = value

    @rx.event
    async def save_modal(self):
        title = self.form_title.strip()
        if not title:
            yield rx.toast.warning("Поле назви повинно бути заповненим!")
            return
        parsed_rate = _parse_rate(self.form_rate_input)
        if parsed_rate is None:
            yield rx.toast.warning("Ставка ПДВ має бути невід'ємним числом!")
            return

        actor = self.user.login if self.user is not None else ""
        svc = NdsRateService()
        try:
            if self.form_mode == "add":
                if not self.has_permission(Action.NDS_RATES_CREATE):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                svc.add_one(
                    NDSRate(
                        title=title,
                        rate=parsed_rate,
                        description=self.form_description.strip() or None,
                        is_default=self.form_is_default,
                    ),
                    actor,
                )
                msg = "Ставку ПДВ додано!"
            else:
                if not self.has_permission(Action.NDS_RATES_EDIT):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                svc.edit_one(
                    NDSRate(
                        id=self.form_id,
                        title=title,
                        rate=parsed_rate,
                        description=self.form_description.strip() or None,
                        is_default=self.form_is_default,
                    ),
                    actor,
                )
                msg = "Ставку ПДВ змінено!"
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час збереження сталася помилка.")
            return

        self.form_open = False
        self._reload_list()
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.refresh_sidebar()
        yield rx.toast.success(msg)

    @rx.event
    def open_history_modal(self, item_id: int, title: str):
        if not self.has_permission(Action.NDS_RATES_HISTORY):
            return rx.toast.error("У Вас немає дозволу на перегляд історії!")
        self._open_history_modal_sync(item_id, title)

    @rx.event
    def set_history_open(self, value: bool):
        self.history_open = value

    @rx.event
    def open_delete_modal(self, item_id: int, title: str):
        if not self.has_permission(Action.NDS_RATES_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        allowed, reason = NdsRateService().can_delete(item_id)
        self.delete_id = item_id
        self.delete_title = title
        self.delete_allowed = allowed
        self.delete_reason = reason
        self.delete_open = True

    @rx.event
    def set_delete_open(self, value: bool):
        self.delete_open = value

    @rx.event
    async def confirm_delete(self):
        if not self.has_permission(Action.NDS_RATES_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = NdsRateService().delete_one(self.delete_id, actor)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час видалення сталася помилка.")
            return

        if ok:
            self.delete_open = False
            self._reload_list()
            from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

            sidebar = await self.get_state(CatalogSidebarState)
            sidebar.refresh_sidebar()
            yield rx.toast.success("Ставку ПДВ видалено!")
        else:
            self.delete_open = False
            yield rx.toast.error("Помилка! Ставку ПДВ не знайдено.")


class AddNdsRateState(AppState):
    @rx.event
    def on_load(self):
        guard = self.access_guard_any(Action.NDS_RATES_CREATE, Action.NDS_RATES_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_NDS_RATES, replace=True)


class EditNdsRateState(AppState):
    @rx.event
    def on_load(self, id: str = ""):
        guard = self.access_guard_any(Action.NDS_RATES_EDIT, Action.NDS_RATES_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_NDS_RATES, replace=True)


class ViewNdsRateState(AppState):
    @rx.event
    def on_load(self, id: str = ""):
        guard = self.access_guard_any(Action.NDS_RATES_VIEW, Action.NDS_RATES_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_NDS_RATES, replace=True)
