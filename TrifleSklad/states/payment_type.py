from typing import List

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.models import PaymentType
from TrifleSklad.services.catalog_dto import PaymentTypeRow
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.payment_type import PaymentTypeService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin


class ListPaymentTypeState(AuditHistoryMixin, AppState):
    HISTORY_TABLE = "payment_types"
    HISTORY_ACTION = Action.PAYMENT_TYPE_HISTORY
    HISTORY_DETAIL_ACTION = Action.PAYMENT_TYPE_HISTORY_DETAIL

    items: List[PaymentTypeRow] = []
    in_progress: bool = True

    # Модалка створення / редагування
    form_open: bool = False
    form_mode: str = "add"
    form_id: int = 0
    form_title: str = ""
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
            Action.PAYMENT_TYPE_EDIT in self.user_actions
            or Action.PAYMENT_TYPE_HISTORY in self.user_actions
        )

    def _reload_list(self) -> None:
        self.items = PaymentTypeService().get_list_with_stats()

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.PAYMENT_TYPE_LIST)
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
        if not self.has_permission(Action.PAYMENT_TYPE_CREATE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        self.form_mode = "add"
        self.form_id = 0
        self.form_title = ""
        self.form_description = ""
        self.form_is_default = False
        self.form_open = True

    def _open_edit_modal_sync(self, item_id: int):
        row = next((r for r in self.items if r.id == item_id), None)
        if row is None:
            item = PaymentTypeService().get_by_id(item_id)
            if item is None:
                return rx.toast.error("Запис не знайдено!")
            self.form_title = item.title or ""
            self.form_description = item.description or ""
            self.form_is_default = bool(item.is_default)
        else:
            self.form_title = row.title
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
        if not self.has_permission(Action.PAYMENT_TYPE_EDIT):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        return self._open_edit_modal_sync(item_id)

    @rx.event
    def on_row_click(self, item_id: int, title: str):
        if self.has_permission(Action.PAYMENT_TYPE_EDIT):
            return self._open_edit_modal_sync(item_id)
        if self.has_permission(Action.PAYMENT_TYPE_HISTORY):
            self._open_history_modal_sync(item_id, title)

    @rx.event
    def set_form_open(self, value: bool):
        self.form_open = value

    @rx.event
    def set_form_title(self, value: str):
        self.form_title = value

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

        actor = self.user.login if self.user is not None else ""
        svc = PaymentTypeService()
        try:
            if self.form_mode == "add":
                if not self.has_permission(Action.PAYMENT_TYPE_CREATE):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                svc.add_one(
                    PaymentType(
                        title=title,
                        description=self.form_description.strip() or None,
                        is_default=self.form_is_default,
                    ),
                    actor,
                )
                msg = "Тип оплати додано!"
            else:
                if not self.has_permission(Action.PAYMENT_TYPE_EDIT):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                svc.edit_one(
                    PaymentType(
                        id=self.form_id,
                        title=title,
                        description=self.form_description.strip() or None,
                        is_default=self.form_is_default,
                    ),
                    actor,
                )
                msg = "Тип оплати змінено!"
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
        if not self.has_permission(Action.PAYMENT_TYPE_HISTORY):
            return rx.toast.error("У Вас немає дозволу на перегляд історії!")
        self._open_history_modal_sync(item_id, title)

    @rx.event
    def set_history_open(self, value: bool):
        self.history_open = value

    @rx.event
    def open_delete_modal(self, item_id: int, title: str):
        if not self.has_permission(Action.PAYMENT_TYPE_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        allowed, reason = PaymentTypeService().can_delete(item_id)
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
        if not self.has_permission(Action.PAYMENT_TYPE_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        actor = self.user.login if self.user is not None else ""
        try:
            ok = PaymentTypeService().delete_one(self.delete_id, actor)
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
            yield rx.toast.success("Тип оплати видалено!")
        else:
            self.delete_open = False
            yield rx.toast.error("Помилка! Тип оплати не знайдено.")


class AddPaymentTypeState(AppState):
    @rx.event
    def on_load(self):
        guard = self.access_guard_any(Action.PAYMENT_TYPE_CREATE, Action.PAYMENT_TYPE_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_PAYMENT_TYPES, replace=True)


class EditPaymentTypeState(AppState):
    @rx.event
    def on_load(self, id: str = ""):
        guard = self.access_guard_any(Action.PAYMENT_TYPE_EDIT, Action.PAYMENT_TYPE_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_PAYMENT_TYPES, replace=True)


class ViewPaymentTypeState(AppState):
    @rx.event
    def on_load(self, id: str = ""):
        guard = self.access_guard_any(Action.PAYMENT_TYPE_VIEW, Action.PAYMENT_TYPE_LIST)
        if guard is not None:
            return guard
        return rx.redirect(routes.CATALOG_PAYMENT_TYPES, replace=True)
