from typing import List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.dao_legacy import (
    ClientIssueDAO,
    MovementDAO,
)
from TrifleSklad.declared import (
    MovementsStatus,
    MovementsType,
    StorageType,
    movements_status_list,
    movements_type_list,
)
from TrifleSklad.models import (
    ClientIssue,
    Movement,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
)
from TrifleSklad.movement.inline_creators import LookupCreatorsMixin
from TrifleSklad.movement.list_mixin import ALL, MovementListFilterMixin
from TrifleSklad.movement.products.backend import ProductsMovementListState
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.movement_edit import FullEditPayload, MovementEditService
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.product import ProductService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.services.worker import WorkerService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.lookup_mixin import LookupMixin
from TrifleSklad.states.movement_cancel_mixin import CancelWithReasonMixin
from TrifleSklad.states.movement_edit_mixin import FullEditMixin
from TrifleSklad.utils.clock import now_local


class ListClientIssueState(MovementListFilterMixin, LookupMixin, AppState):
    items: List[ClientIssue] = []
    in_progress: bool = True

    filter_recipient: str = ALL
    filter_client: str = ALL

    def _load_section_filter_options(self):
        self.lookup_init_slot(
            "filter_incoming_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.filter_incoming_storage,
            allow_all=True,
        )
        self.lookup_init_slot(
            "filter_recipient",
            "worker",
            selected_id=self.filter_recipient,
            allow_all=True,
        )
        self.lookup_init_slot(
            "filter_client",
            "storage",
            filters={"type_in": [StorageType.CLIENT]},
            selected_id=self.filter_client,
            allow_all=True,
        )

    def _reset_section_filter_values(self):
        self.filter_recipient = ALL
        self.filter_client = ALL
        self.lookup_set_value("filter_incoming_storage", ALL)
        self.lookup_set_value("filter_recipient", ALL)
        self.lookup_set_value("filter_client", ALL)

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "filter_incoming_storage":
            self.filter_incoming_storage = item_id
            return self._apply_filters()
        if slot == "filter_recipient":
            self.filter_recipient = item_id
            return self._apply_filters()
        if slot == "filter_client":
            self.filter_client = item_id
            return self._apply_filters()

    def _reload(self):
        self._all_pages, self.items = ClientIssueDAO.get_paginated(
            self._current_page,
            self._limit,
            self._date_from_eff(),
            self._date_to_eff(),
            self.selected_statuses,
            incoming_storage=self.filter_incoming_storage,
            destination_storage=self.filter_client,
            incoming_owner=self.filter_incoming_owner,
            recipient=self.filter_recipient,
            catalog_ids=self.selected_catalog_ids,
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
        )

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.CLIENT_ISSUES_LIST)
        if guard is not None:
            yield guard
            return
        self.in_progress = True
        self._enter_list()
        self._reload()
        self.in_progress = False

    @rx.event
    def on_click_add(self):
        return rx.redirect(routes.MOVEMENT_CLIENT_ISSUES_ADD)

    @rx.event
    def on_change_filter_recipient(self, value: str):
        self.filter_recipient = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_client(self, value: str):
        self.filter_client = value
        return self._apply_filters()

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(
            self.filter_date_enabled
            or self.selected_statuses
            or self.selected_catalog_ids
            or self.filter_incoming_storage != ALL
            or self.filter_incoming_owner != ALL
            or self.filter_client != ALL
            or self.filter_recipient != ALL
        )

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def get_items(self) -> List[Tuple[int, ClientIssue]]:
        return [(index, item) for index, item in enumerate(self.items)]

    @rx.var
    def get_movement_statuses(self) -> List[str]:
        return movements_status_list


class ViewClientIssueState(CancelWithReasonMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "client_issues"
    HISTORY_ACTION = Action.CLIENT_ISSUES_HISTORY
    HISTORY_DETAIL_ACTION = Action.CLIENT_ISSUES_HISTORY_DETAIL

    item: ClientIssue = ClientIssue(
        id_recipient=-1,
        contract_number="",
        installation_address="",
        movement=Movement(
            id_incoming_storage=-1,
            id_incoming_owner=-1,
            date=now_local().date().__str__(),
            comment="",
            status=MovementsStatus.CREATED,
            type=MovementsType.CLIENT_ISSUE,
            total_cost=0.0,
            products_catalog=[],
        ),
    )
    in_process: bool = True

    _products_selector_state: Optional[ProductsMovementListState] = None

    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.CLIENT_ISSUES_VIEW)
        if guard is not None:
            yield guard
            return
        if not id or not str(id).strip().isdigit():
            return
        self.in_process = True
        item = ClientIssueDAO.get_by_id_with_movement_product_storage_owner_recipient(int(id))
        if item is None:
            self.in_process = False
            yield rx.redirect(routes.MOVEMENT_CLIENT_ISSUES)
            yield rx.toast.error("Запис не знайдено!")
            return
        self.item = item
        self._products_selector_state = await self.get_state(ProductsMovementListState)
        await self._products_selector_state.on_load()
        self._products_selector_state.set_view_mode(True)

        all_products: List[Product] = []
        for product_category in self.item.movement.products_catalog:
            for product in product_category.products:
                product.product_catalog = product_category.product
                all_products.append(product)
        self._products_selector_state.items = all_products
        self._load_history(self.item.id)
        self._restore_or_reset_conflict_dialog(
            self.item.id,
            [p.id for p in all_products],
            is_canceled=self.current_is_canceled,
        )
        self.in_process = False

    @rx.event
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.MOVEMENT_CLIENT_ISSUES_EDIT_ID + str(self.item.id))

    @rx.var
    def item_status(self) -> str:
        return movements_status_list[self.item.movement.status]

    @rx.var
    def current_is_canceled(self) -> bool:
        return self.item is not None and self.item.movement.status == MovementsStatus.CANCELED

    @rx.event
    def on_click_cancel(self):
        if not self.has_permission(Action.CLIENT_ISSUES_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None or self._products_selector_state is None:
            yield rx.toast.error("Не обрано запис для скасування!")
            return
        if self.item.movement.status == MovementsStatus.CANCELED:
            yield rx.toast.error("Видачу вже скасовано!")
            return

        list_id_products: List[int] = [p.id for p in self._products_selector_state.items]

        related_movements = MovementDAO.get_with_products_from_id(list_id_products, self.item.id)
        if related_movements:
            self.cancel_conflict_movements = related_movements
            self.is_cancel_conflict_dialog_open = True
            yield rx.toast.error("Скасування неможливе: товар бере участь у пізніших рухах!")
            return

        flag, text = MovementDAO.cancel_movement(self.item.id, self.user.login, reason=self.cancel_reason)
        if not flag:
            yield rx.toast.error(text)
            return

        ProductService().undelete_list(list_id_products)
        MovementDAO.restore_products_to_previous_location(list_id_products, self.item.id)
        yield rx.toast.success("Видачу скасовано!")
        yield ListClientIssueState.on_load()
        yield rx.redirect(f"{routes.MOVEMENT_CLIENT_ISSUES_VIEW_ID}{self.item.id}")


class AddClientIssueState(LookupCreatorsMixin, LookupMixin, AppState):
    item: ClientIssue = ClientIssue(
        id_recipient=-1,
        contract_number="",
        installation_address="",
        movement=Movement(
            id_incoming_storage=-1,
            id_incoming_owner=-1,
            id_destination_storage=-1,
            id_destination_owner=-1,
            date=now_local().date().__str__(),
            comment="",
            status=MovementsStatus.CREATED,
            type=MovementsType.CLIENT_ISSUE,
            total_cost=0.0,
            products_catalog=[],
        ),
    )

    list_owners: List[Tuple[str, str]] = []

    is_open_product_dialog: bool = False

    _products_selector_state: Optional[ProductsMovementListState] = None

    def _load_owners(self):
        self.list_owners = [(item.title, str(item.id)) for item in OwnerService().get_list_items()]

    def _init_lookup_slots(self):
        self.lookup_init_slot(
            "incoming_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.item.movement.id_incoming_storage,
        )
        self.lookup_init_slot(
            "destination_storage",
            "storage",
            filters={"type_in": [StorageType.CLIENT]},
            selected_id=self.item.movement.id_destination_storage,
        )
        self.lookup_init_slot(
            "recipient",
            "worker",
            selected_id=self.item.id_recipient,
        )

    @rx.event
    async def on_load(self):
        guard = self.access_guard(Action.CLIENT_ISSUES_CREATE)
        if guard is not None:
            yield guard
            return

        self.item = ClientIssue(
            id_recipient=-1,
            contract_number="",
            installation_address="",
            movement=Movement(
                id_incoming_storage=-1,
                id_incoming_owner=-1,
                id_destination_storage=-1,
                id_destination_owner=-1,
                date=now_local().date().__str__(),
                comment="",
                status=MovementsStatus.CREATED,
                type=MovementsType.CLIENT_ISSUE,
                total_cost=0.0,
                products_catalog=[],
            ),
        )
        self.is_open_product_dialog = False

        self._load_owners()

        self._products_selector_state = await self.get_state(ProductsMovementListState)
        await self._products_selector_state.on_load()
        self._products_selector_state.set_view_mode(False)
        self._products_selector_state.set_require_serial(True)

        default_storage = StorageService().get_default_id(StorageType.WAREHOUSE)
        if default_storage is not None:
            self.item.movement.id_incoming_storage = default_storage
            self._products_selector_state.filter_by_storage = default_storage
        default_owner = OwnerService().get_default_id()
        if default_owner is not None:
            self.item.movement.id_incoming_owner = default_owner
            self.item.movement.id_destination_owner = default_owner
            self._products_selector_state.filter_by_owner = default_owner
        default_worker = WorkerService().get_default_id()
        if default_worker is not None:
            self.item.id_recipient = default_worker

        self._init_lookup_slots()

    @rx.var
    def id_incoming_storage(self) -> str:
        return str(self.item.movement.id_incoming_storage)

    @rx.var
    def id_incoming_owner(self) -> str:
        return str(self.item.movement.id_incoming_owner)

    @rx.var
    def id_destination_storage(self) -> str:
        return str(self.item.movement.id_destination_storage)

    @rx.var
    def id_destination_owner(self) -> str:
        return str(self.item.movement.id_destination_owner)

    @rx.var
    def id_recipient(self) -> str:
        return str(self.item.id_recipient)

    @rx.var
    def status(self) -> str:
        return movements_status_list[self.item.movement.status]

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "incoming_storage":
            self.on_change_id_incoming_storage(item_id)
        elif slot == "destination_storage":
            self.on_change_id_destination_storage(item_id)
        elif slot == "recipient":
            self.on_change_id_recipient(item_id)

    @rx.event
    def on_change_id_incoming_storage(self, value: str):
        self.item.movement.id_incoming_storage = int(value) if value.lstrip("-").isdigit() else -1
        if self._products_selector_state is not None:
            self._products_selector_state.filter_by_storage = (
                int(self.item.movement.id_incoming_storage)
                if self.item.movement.id_incoming_storage != ""
                else -1
            )
            self._products_selector_state.items = []

    @rx.event
    def on_change_id_incoming_owner(self, value: str):
        self.item.movement.id_incoming_owner = int(value)
        self.item.movement.id_destination_owner = int(value)
        self._products_selector_state.filter_by_owner = (
            int(self.item.movement.id_incoming_owner)
            if self.item.movement.id_incoming_owner != ""
            else -1
        )
        self._products_selector_state.items = []

    @rx.event
    def on_change_id_destination_storage(self, value: str):
        if not value.lstrip("-").isdigit():
            self.item.movement.id_destination_storage = -1
            return
        self.item.movement.id_destination_storage = int(value)
        client = StorageService().get_by_id(int(value))
        if client is not None:
            if client.address:
                self.item.installation_address = client.address
            if client.id_responsible:
                self.item.id_recipient = client.id_responsible
                self.lookup_set_value("recipient", client.id_responsible)

    @rx.event
    def on_change_id_recipient(self, value: str):
        self.item.id_recipient = int(value) if value.lstrip("-").isdigit() else -1

    @rx.event
    def on_change_contract_number(self, value: str):
        self.item.contract_number = value

    @rx.event
    def on_change_installation_address(self, value: str):
        self.item.installation_address = value

    @rx.event
    def on_change_status(self, value: str):
        status = None
        for index, status_text in enumerate(movements_status_list):
            if status_text == value:
                status = index
                break
        if status is not None:
            self.item.movement.status = status

    @rx.event
    def on_change_date(self, value: str):
        self.item.movement.date = value

    @rx.event
    def on_change_comment(self, value: str):
        self.item.movement.comment = value

    @rx.event
    def on_close_product_dialog(self):
        self.is_open_product_dialog = False

    @rx.var
    def item_status(self) -> str:
        return movements_status_list[self.item.movement.status]

    @rx.var
    def get_movement_statuses(self) -> List[str]:
        return movements_status_list

    @rx.var
    def editable_statuses(self) -> List[str]:
        return [
            status
            for index, status in enumerate(movements_status_list)
            if index != MovementsStatus.CANCELED
        ]

    def _after_create_storage(self, new_id: int):
        if self.st_slot == "incoming":
            self.item.movement.id_incoming_storage = new_id
            self.lookup_set_value("incoming_storage", new_id)
            if self._products_selector_state is not None:
                self._products_selector_state.filter_by_storage = new_id
                self._products_selector_state.items = []
        else:
            self.item.movement.id_destination_storage = new_id
            self.lookup_set_value("destination_storage", new_id)
            client = StorageService().get_by_id(new_id)
            if client is not None:
                if client.address:
                    self.item.installation_address = client.address
                if client.id_responsible:
                    self.item.id_recipient = client.id_responsible
                    self.lookup_set_value("recipient", client.id_responsible)

    def _after_create_owner(self, new_id: int):
        self._load_owners()
        self.item.movement.id_incoming_owner = new_id
        self.item.movement.id_destination_owner = new_id
        if self._products_selector_state is not None:
            self._products_selector_state.filter_by_owner = new_id
            self._products_selector_state.items = []

    def _after_create_worker(self, new_id: int):
        self.item.id_recipient = new_id
        self.lookup_set_value("recipient", new_id)

    async def _reset_for_continue(self):
        m = self.item.movement
        keep = dict(
            date=m.date,
            id_incoming_storage=m.id_incoming_storage,
            id_incoming_owner=m.id_incoming_owner,
            id_destination_storage=m.id_destination_storage,
            id_destination_owner=m.id_destination_owner,
            id_recipient=self.item.id_recipient,
            status=m.status,
        )
        self.item = ClientIssue(
            id_recipient=keep["id_recipient"],
            contract_number="",
            installation_address="",
            movement=Movement(
                id_incoming_storage=keep["id_incoming_storage"],
                id_incoming_owner=keep["id_incoming_owner"],
                id_destination_storage=keep["id_destination_storage"],
                id_destination_owner=keep["id_destination_owner"],
                date=keep["date"],
                comment="",
                status=keep["status"],
                type=MovementsType.CLIENT_ISSUE,
                total_cost=0.0,
                products_catalog=[],
            ),
        )

        self._load_owners()
        self._init_lookup_slots()

        await self._products_selector_state.on_load()
        self._products_selector_state.set_view_mode(False)
        self._products_selector_state.set_require_serial(True)
        if keep["id_incoming_storage"] != -1:
            self._products_selector_state.filter_by_storage = keep["id_incoming_storage"]
        if keep["id_incoming_owner"] != -1:
            self._products_selector_state.filter_by_owner = keep["id_incoming_owner"]

    @rx.event
    async def add_one(self, keep: bool = False):
        if not self.has_permission(Action.CLIENT_ISSUES_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item.movement.id_incoming_storage == -1:
            yield rx.toast.error("Не обрано склад відправлення!")
            return
        if self.item.movement.id_incoming_owner == -1:
            yield rx.toast.error("Не обрано власника відправлення!")
            return
        if self.item.id_recipient == -1:
            yield rx.toast.error("Не обрано отримувача!")
            return
        if self._products_selector_state is None or len(self._products_selector_state.items) == 0:
            yield rx.toast.error("Список ТМЦ для видачі порожній!")
            return
        if self.item.movement.id_destination_storage == -1:
            yield rx.toast.error("Не обрано клієнта!")
            return
        if self.item.installation_address.strip() == "":
            yield rx.toast.error("Не вказано адресу встановлення!")
            return

        if not StorageService().is_type(self.item.movement.id_incoming_storage, StorageType.WAREHOUSE):
            yield rx.toast.error("Видача можлива лише зі складу!")
            return
        if not StorageService().is_type(self.item.movement.id_destination_storage, StorageType.CLIENT):
            yield rx.toast.error("Видача можлива лише клієнту!")
            return

        self.item.movement.id_user = self.user.login

        ok, msg, products_list = self._products_selector_state.resolve_movement_products()
        if not ok:
            yield rx.toast.error(msg)
            return

        products_catalog: List[ProductCatalog] = []
        movement_products_catalog: List[MovementProductsCatalog] = []

        for product in products_list:
            if product.product_catalog not in products_catalog:
                products_catalog.append(product.product_catalog)

        for product_catalog in products_catalog:
            movement_product_catalog: MovementProductsCatalog = MovementProductsCatalog(
                id_movement=self.item.movement.id,
                id_product_catalog=product_catalog.id,
                count=0,
                products=[],
            )
            for product in products_list:
                if product.id_product_catalog == product_catalog.id:
                    movement_product_catalog.products.append(product)
                    movement_product_catalog.count += 1
            movement_products_catalog.append(movement_product_catalog)

        self.item.movement.products_catalog = movement_products_catalog

        flag, text, id = ClientIssueDAO.add_one(self.item, self.user.login)
        if flag:
            serials = {
                p.id: p.serial_number
                for p in products_list
                if p.product_catalog is not None and p.product_catalog.uniq
            }
            ProductService().update_serial_numbers(serials)
            ProductService().apply_issue_relocation(
                products_list,
                int(self.item.movement.id_destination_owner),
                int(self.item.movement.id_destination_storage),
            )
            if keep:
                await self._reset_for_continue()
                yield rx.toast.success(text)
                return
            yield rx.toast.success(text)
            yield ListClientIssueState.on_load()
            yield rx.redirect(f"{routes.MOVEMENT_CLIENT_ISSUES_VIEW_ID}{id}", replace=True)
            return
        yield rx.toast.error(text)


class EditClientIssueState(FullEditMixin, LookupMixin, AppState):
    MOVEMENT_TYPE = MovementsType.CLIENT_ISSUE

    item: Optional[ClientIssue] = None
    in_process: bool = True

    list_owners: List[Tuple[str, str]] = []

    is_open_product_dialog: bool = False

    _products_selector_state: Optional[ProductsMovementListState] = None

    def _load_owners(self):
        self.list_owners = [(item.title, str(item.id)) for item in OwnerService().get_list_items()]

    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.CLIENT_ISSUES_EDIT)
        if guard is not None:
            yield guard
            return

        self.in_process = True
        self.is_open_product_dialog = False
        self._load_owners()

        self.item = ClientIssueDAO.get_by_id_with_all_relationship(int(id))
        if self.item is None:
            self.in_process = False
            yield rx.redirect(routes.MOVEMENT_CLIENT_ISSUES)
            yield rx.toast.error("Запис не знайдено!")
            return

        self._load_editability(self.item.id)
        self.lookup_init_slot(
            "incoming_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.item.movement.id_incoming_storage,
        )
        self.lookup_init_slot(
            "destination_storage",
            "storage",
            filters={"type_in": [StorageType.CLIENT]},
            selected_id=self.item.movement.id_destination_storage,
        )
        self.lookup_init_slot(
            "recipient",
            "worker",
            selected_id=self.item.id_recipient,
        )

        self._products_selector_state = await self.get_state(ProductsMovementListState)
        await self._products_selector_state.on_load()
        self._products_selector_state.set_view_mode(not self.can_edit_full)
        self._products_selector_state.set_require_serial(True)
        self._products_selector_state.filter_by_storage = self.item.movement.id_incoming_storage
        self._products_selector_state.filter_by_owner = self.item.movement.id_incoming_owner

        all_products: List[Product] = []
        for product_category in self.item.movement.products_catalog:
            for product in product_category.products:
                product.product_catalog = product_category.product
                all_products.append(product)
        self._products_selector_state.prefill_for_edit(all_products)
        self.in_process = False

    @rx.var
    def id_incoming_storage(self) -> str:
        return str(self.item.movement.id_incoming_storage) if self.item is not None else ""

    @rx.var
    def id_incoming_owner(self) -> str:
        return str(self.item.movement.id_incoming_owner) if self.item is not None else ""

    @rx.var
    def id_destination_storage(self) -> str:
        return str(self.item.movement.id_destination_storage) if self.item is not None else ""

    @rx.var
    def id_destination_owner(self) -> str:
        return str(self.item.movement.id_destination_owner) if self.item is not None else ""

    @rx.var
    def id_recipient(self) -> str:
        return str(self.item.id_recipient) if self.item is not None else ""

    @rx.var
    def status(self) -> str:
        return movements_status_list[self.item.movement.status] if self.item is not None else ""

    @rx.var
    def item_status(self) -> str:
        return movements_status_list[self.item.movement.status] if self.item is not None else ""

    @rx.var
    def get_movement_statuses(self) -> List[str]:
        return movements_status_list

    @rx.var
    def editable_statuses(self) -> List[str]:
        return [
            status
            for index, status in enumerate(movements_status_list)
            if index != MovementsStatus.CANCELED
        ]

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "incoming_storage":
            return self.on_change_id_incoming_storage(item_id)
        if slot == "destination_storage":
            self.on_change_id_destination_storage(item_id)
        elif slot == "recipient":
            self.on_change_id_recipient(item_id)

    @rx.event
    def on_change_id_incoming_storage(self, value: str):
        if self.item is None or not value.lstrip("-").isdigit():
            return
        if not self.can_edit_full:
            return
        self.item.movement.id_incoming_storage = int(value)
        if self._products_selector_state is not None:
            self._products_selector_state.filter_by_storage = int(value)
            self._products_selector_state.items = []
        yield rx.toast.warning("Перелік ТМЦ очищено — оберіть одиниці на новому складі!")

    @rx.event
    def on_change_id_incoming_owner(self, value: str):
        if self.item is None or not self.can_edit_full or not value.lstrip("-").isdigit():
            return
        self.item.movement.id_incoming_owner = int(value)
        self.item.movement.id_destination_owner = int(value)
        if self._products_selector_state is not None:
            self._products_selector_state.filter_by_owner = int(value)
            self._products_selector_state.items = []
        yield rx.toast.warning("Перелік ТМЦ очищено — оберіть одиниці нового власника!")

    @rx.event
    def on_change_id_destination_storage(self, value: str):
        if self.item is not None and self.can_edit_full and value.lstrip("-").isdigit():
            self.item.movement.id_destination_storage = int(value)

    @rx.event
    def on_change_id_recipient(self, value: str):
        if self.item is not None and self.can_edit_full and value.lstrip("-").isdigit():
            self.item.id_recipient = int(value)

    @rx.event
    def on_change_contract_number(self, value: str):
        if self.item is not None:
            self.item.contract_number = value

    @rx.event
    def on_change_installation_address(self, value: str):
        if self.item is not None:
            self.item.installation_address = value

    @rx.event
    def on_change_status(self, value: str):
        if self.item is None:
            return
        for index, status_text in enumerate(movements_status_list):
            if status_text == value:
                self.item.movement.status = index
                return

    @rx.event
    def on_change_date(self, value: str):
        if self.item is not None and self.can_edit_full:
            self.item.movement.date = value

    @rx.event
    def on_change_comment(self, value: str):
        if self.item is not None:
            self.item.movement.comment = value

    @rx.event
    def on_close_product_dialog(self):
        self.is_open_product_dialog = False

    @rx.event
    def edit_one(self):
        if not self.has_permission(Action.CLIENT_ISSUES_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            yield rx.toast.error("Запис не завантажено!")
            return
        if self.item.movement.id_incoming_storage == -1:
            yield rx.toast.error("Не обрано склад відправлення!")
            return
        if self.item.movement.id_incoming_owner == -1:
            yield rx.toast.error("Не обрано власника відправлення!")
            return
        if self.item.id_recipient == -1:
            yield rx.toast.error("Не обрано отримувача!")
            return
        if self._products_selector_state is None or len(self._products_selector_state.items) == 0:
            yield rx.toast.error("Список ТМЦ для видачі порожній!")
            return
        if self.item.installation_address.strip() == "":
            yield rx.toast.error("Не вказано адресу встановлення!")
            return
        if self.item.movement.status == MovementsStatus.CANCELED:
            yield rx.toast.error("Скасування виконується кнопкою «Скасувати», а не через редагування!")
            return

        self.item.movement.id_user = self.user.login

        if self.can_edit_full:
            if self.item.movement.id_destination_storage == -1:
                yield rx.toast.error("Не обрано клієнта!")
                return
            if not StorageService().is_type(self.item.movement.id_incoming_storage, StorageType.WAREHOUSE):
                yield rx.toast.error("Видача клієнту можлива лише зі складу!")
                return
            if not StorageService().is_type(self.item.movement.id_destination_storage, StorageType.CLIENT):
                yield rx.toast.error("Місцем призначення має бути клієнт!")
                return
            flag, text, plan = self._products_selector_state.collect_unit_plan()
            if not flag:
                yield rx.toast.error(text)
                return
            try:
                MovementEditService().save_full(
                    FullEditPayload(
                        movement_id=self.item.id,
                        movement_type=MovementsType.CLIENT_ISSUE,
                        reason=self.edit_reason,
                        header={
                            "date": self.item.movement.date,
                            "id_incoming_storage": self.item.movement.id_incoming_storage,
                            "id_incoming_owner": self.item.movement.id_incoming_owner,
                            "id_destination_storage": self.item.movement.id_destination_storage,
                            "id_destination_owner": self.item.movement.id_destination_owner,
                            "status": self.item.movement.status,
                            "comment": self.item.movement.comment,
                        },
                        child={
                            "id_recipient": self.item.id_recipient,
                            "contract_number": self.item.contract_number,
                            "installation_address": self.item.installation_address,
                        },
                        unit_plan=plan,
                        serials=self._products_selector_state.collect_serials(),
                    ),
                    self.user.login,
                )
            except ServiceError as e:
                yield rx.toast.error(str(e))
                return
            yield rx.toast.success("Видачу клієнту змінено!")
            yield ListClientIssueState.on_load()
            yield rx.redirect(f"{routes.MOVEMENT_CLIENT_ISSUES_VIEW_ID}{self.item.id}", replace=True)
            return

        flag, text, id = ClientIssueDAO.edit_one(self.item, self.user.login)
        if flag:
            yield rx.toast.success(text)
            yield ListClientIssueState.on_load()
            yield rx.redirect(f"{routes.MOVEMENT_CLIENT_ISSUES_VIEW_ID}{id}", replace=True)
            return
        yield rx.toast.error(text)
