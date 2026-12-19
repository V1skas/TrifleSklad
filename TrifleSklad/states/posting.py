"""Стейти для самостійної операції «Оприбуткування поза постачанням» (TS-55).

На відміну від постачань (`Admission`), поля «Постачальник» та «Спосіб оплати»
можуть лишатися порожніми (сентинел `"none"` у Radix `rx.select`, `None` у БД).
"""

from typing import List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import (
    MovementsStatus,
    MovementsType,
    StorageType,
    admission_nds_split,
    movements_status_list,
)
from TrifleSklad.models import Movement, MovementProductsCatalog, Posting
from TrifleSklad.movement.inline_creators import LookupCreatorsMixin
from TrifleSklad.movement.list_mixin import ALL, MovementListFilterMixin
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.nds_rate import NdsRateService
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.payment_type import PaymentTypeService
from TrifleSklad.services.receipt import PostingService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.states.admission import (
    MovementProductCatalogAddEditFormState,
    MovementProductCatalogDetailedViewState,
    _admission_unit_lines,
    _format_money,
    _line_cost,
    _qty_label,
    _residual_label,
)
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.lookup_mixin import LookupMixin
from TrifleSklad.states.movement_cancel_mixin import CancelWithReasonMixin
from TrifleSklad.states.movement_edit_mixin import FullEditMixin
from TrifleSklad.utils.clock import now_local

NONE_VALUE = "none"
NONE_LABEL = "Не вказано"


def _empty_posting() -> Posting:
    return Posting(
        id_payment_type=None,
        id_supplier=None,
        flag_nds=False,
        id_nds_rate=None,
        dollar_rate=0.0,
        invoice_number=None,
        movement=Movement(
            id_destination_storage=-1,
            id_destination_owner=-1,
            date=now_local().date().__str__(),
            comment="",
            status=MovementsStatus.CREATED,
            type=MovementsType.POSTING,
            total_cost=0.0,
            products_catalog=[],
        ),
    )


def _parse_optional_fk(value: str) -> Optional[int]:
    if not value or value in (NONE_VALUE, "None", "null"):
        return None
    try:
        parsed = int(value)
        return parsed if parsed > 0 else None
    except ValueError:
        return None


class _PostingLookupsMixin(rx.State, mixin=True):
    """Спільне завантаження довідників, обчислення ПДВ/разом та керування рядками
    для AddPostingState та EditPostingState."""

    list_owners: List[Tuple[str, str]] = []
    list_payment_types: List[Tuple[str, str]] = []
    list_nds_rates: List[Tuple[str, str]] = []
    nds_rates_cache: List[Tuple[int, float]] = []

    def _load_owners(self):
        self.list_owners = [(item.title, str(item.id)) for item in OwnerService().get_list_items()]

    def _load_payment_types(self):
        self.list_payment_types = [
            (NONE_LABEL, NONE_VALUE),
            *[(item.title, str(item.id)) for item in PaymentTypeService().get_list_items()],
        ]

    def _load_nds_rates(self):
        rates = NdsRateService().get_list_items()
        self.list_nds_rates = [(item.title, str(item.id)) for item in rates]
        self.nds_rates_cache = [(item.id, item.rate) for item in rates]

    def _load_all_lookups(self):
        self._load_owners()
        self._load_payment_types()
        self._load_nds_rates()

    def _get_nds_rate_value(self) -> float:
        if self.item is None or self.item.id_nds_rate is None:
            return 0.0
        for rid, rate in self.nds_rates_cache:
            if rid == self.item.id_nds_rate:
                return rate
        return 0.0

    def _nds_split(self) -> Tuple[float, float, float]:
        if self.item is None:
            return 0.0, 0.0, 0.0
        lines = [
            line
            for pc in self.item.movement.products_catalog
            for line in _admission_unit_lines(pc)
        ]
        return admission_nds_split(lines, self._get_nds_rate_value(), self.item.flag_nds)

    def _recompute_total(self):
        if self.item is not None:
            self.item.movement.total_cost = self._nds_split()[2]


class ListPostingState(MovementListFilterMixin, LookupMixin, AppState):
    items: List[Posting] = []
    in_progress: bool = True

    filter_supplier: str = ALL

    def _load_section_filter_options(self):
        self.lookup_init_slot(
            "filter_supplier",
            "supplier",
            selected_id=self.filter_supplier,
            allow_all=True,
        )
        self.lookup_init_slot(
            "filter_destination_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.filter_destination_storage,
            allow_all=True,
        )

    def _reset_section_filter_values(self):
        self.filter_supplier = ALL
        self.lookup_set_value("filter_supplier", ALL)
        self.lookup_set_value("filter_destination_storage", ALL)

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "filter_supplier":
            self.filter_supplier = item_id
            return self._apply_filters()
        if slot == "filter_destination_storage":
            self.filter_destination_storage = item_id
            return self._apply_filters()

    def _reload(self):
        self._all_pages, self.items = PostingService().get_paginated(
            self._current_page,
            self._limit,
            self._date_from_eff(),
            self._date_to_eff(),
            self.selected_statuses,
            destination_storage=self.filter_destination_storage,
            destination_owner=self.filter_destination_owner,
            supplier=self.filter_supplier,
            catalog_ids=self.selected_catalog_ids,
            sort_by=self.sort_by,
            sort_dir=self.sort_dir,
            sort_specs=self.sort_specs,
        )

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(
            self.filter_date_enabled
            or self.selected_statuses
            or self.selected_catalog_ids
            or self.filter_destination_storage != ALL
            or self.filter_destination_owner != ALL
            or self.filter_supplier != ALL
        )

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def get_items(
        self,
    ) -> List[Tuple[int, int, str, str, str, str, str, str, str, str]]:
        """(idx, id, date, supplier_title, storage_title, owner_title, payment_title,
        total_cost_str, nds_str, status_str) — плоский кортеж, щоб JS не читав
        `.title` у None для необов'язкових постачальника/типу оплати."""
        rows = []
        for idx, item in enumerate(self.items):
            m = item.movement
            sup_title = item.supplier.title if item.supplier is not None else NONE_LABEL
            st_title = (
                m.destination_storage.title if m is not None and m.destination_storage is not None else "—"
            )
            ow_title = (
                m.destination_owner.title if m is not None and m.destination_owner is not None else "—"
            )
            pt_title = item.payment_type.title if item.payment_type is not None else NONE_LABEL
            cost_str = _format_money(m.total_cost if m is not None else 0.0)
            nds_str = "Так" if item.flag_nds else "Ні"
            status_val = m.status if m is not None else 0
            status_str = (
                movements_status_list[status_val]
                if 0 <= status_val < len(movements_status_list)
                else "—"
            )
            rows.append(
                (
                    idx,
                    item.id,
                    m.date if m is not None else "",
                    sup_title,
                    st_title,
                    ow_title,
                    pt_title,
                    cost_str,
                    nds_str,
                    status_str,
                )
            )
        return rows

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.POSTINGS_LIST)
        if guard is not None:
            yield guard
            return
        self.in_progress = True
        self._enter_list()
        self._reload()
        self.in_progress = False

    @rx.event
    def on_click_add(self):
        return rx.redirect(routes.MOVEMENT_POSTINGS_ADD)

    @rx.event
    def on_change_filter_supplier(self, value: str):
        self.filter_supplier = value
        return self._apply_filters()


class AddPostingState(_PostingLookupsMixin, LookupCreatorsMixin, LookupMixin, AppState):
    class ProductCatalogDialogPages:
        EDIT = "edit"
        VIEW = "view"
        EMPTY = "empty"

    item: Posting = _empty_posting()
    current_product_catalog_index: int = -1

    is_open_product_catalog_dialog: bool = False
    product_catalog_dialog_page: str = ""
    is_product_dialog_view_mode: bool = False

    def _init_lookup_slots(self):
        self.lookup_init_slot(
            "supplier",
            "supplier",
            selected_id=self.item.id_supplier or "",
        )
        self.lookup_init_slot(
            "destination_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.item.movement.id_destination_storage,
        )

    @rx.event
    def on_load(self):
        guard = self.access_guard(Action.POSTINGS_CREATE)
        if guard is not None:
            yield guard
            return

        self.item = _empty_posting()
        self.current_product_catalog_index = -1
        self.is_open_product_catalog_dialog = False
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EMPTY

        self._load_all_lookups()

        default_storage = StorageService().get_default_id(StorageType.WAREHOUSE)
        if default_storage is not None:
            self.item.movement.id_destination_storage = default_storage
        default_owner = OwnerService().get_default_id()
        if default_owner is not None:
            self.item.movement.id_destination_owner = default_owner
        default_nds_rate = NdsRateService().get_default_id()
        if default_nds_rate is not None:
            self.item.id_nds_rate = default_nds_rate
        self._init_lookup_slots()

    @rx.var
    def id_destination_storage(self) -> str:
        return str(self.item.movement.id_destination_storage)

    @rx.var
    def id_destination_owner(self) -> str:
        return str(self.item.movement.id_destination_owner)

    @rx.var
    def id_supplier(self) -> str:
        return str(self.item.id_supplier) if self.item.id_supplier is not None else NONE_VALUE

    @rx.var
    def status(self) -> str:
        return movements_status_list[self.item.movement.status]

    @rx.var
    def id_payment_type(self) -> str:
        return str(self.item.id_payment_type) if self.item.id_payment_type is not None else NONE_VALUE

    @rx.var
    def flag_nds(self) -> str:
        return str(self.item.flag_nds)

    @rx.var
    def dollar_rate(self) -> str:
        return str(self.item.dollar_rate)

    @rx.var
    def id_nds_rate(self) -> str:
        return str(self.item.id_nds_rate) if self.item.id_nds_rate is not None else ""

    @rx.var
    def invoice_number(self) -> str:
        return self.item.invoice_number if self.item.invoice_number is not None else ""

    @rx.var
    def subtotal_display(self) -> str:
        return _format_money(self._nds_split()[0])

    @rx.var
    def nds_amount_display(self) -> str:
        return _format_money(self._nds_split()[1])

    @rx.var
    def total_display(self) -> str:
        return _format_money(self._nds_split()[2])

    @rx.var
    def editable_statuses(self) -> List[str]:
        return [
            status
            for index, status in enumerate(movements_status_list)
            if index != MovementsStatus.CANCELED
        ]

    @rx.var
    def item_movement_products_catalog_list(
        self,
    ) -> List[Tuple[int, MovementProductsCatalog, str, str, str, str]]:
        return [
            (
                index,
                pc,
                _format_money(pc.price),
                _format_money(_line_cost(pc)),
                _residual_label(pc),
                _qty_label(pc),
            )
            for index, pc in enumerate(self.item.movement.products_catalog)
        ]

    @rx.var
    def has_item_movement_products_catalog(self) -> bool:
        return len(self.item.movement.products_catalog) > 0

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "supplier":
            self.item.id_supplier = _parse_optional_fk(item_id)
        elif slot == "destination_storage":
            if item_id.lstrip("-").isdigit():
                self.item.movement.id_destination_storage = int(item_id)

    @rx.event
    def on_change_id_destination_storage(self, value: str):
        self.item.movement.id_destination_storage = int(value)

    @rx.event
    def on_change_id_destination_owner(self, value: str):
        self.item.movement.id_destination_owner = int(value)

    @rx.event
    def on_change_id_supplier(self, value: str):
        self.item.id_supplier = _parse_optional_fk(value)

    @rx.event
    def on_change_status(self, value: str):
        for index, status_text in enumerate(movements_status_list):
            if status_text == value:
                self.item.movement.status = index
                return

    @rx.event
    def on_change_id_payment_type(self, value: str):
        self.item.id_payment_type = _parse_optional_fk(value)

    @rx.event
    def on_change_flag_nds(self, value: bool):
        self.item.flag_nds = value
        self._recompute_total()

    @rx.event
    def on_change_id_nds_rate(self, value: str):
        self.item.id_nds_rate = _parse_optional_fk(value)
        self._recompute_total()

    @rx.event
    def on_change_invoice_number(self, value: str):
        self.item.invoice_number = value if value != "" else None

    @rx.event
    def on_change_dollar_rate(self, value: str):
        try:
            self.item.dollar_rate = float(value)
        except ValueError:
            self.item.dollar_rate = 0.0

    @rx.event
    def on_change_date(self, value: str):
        self.item.movement.date = value

    @rx.event
    def on_change_comment(self, value: str):
        self.item.movement.comment = value

    @rx.event
    def on_close_product_catalog_dialog(self):
        self.is_open_product_catalog_dialog = False

    @rx.event
    async def view_product_catalog_dialog(self, index: int):
        view_state = await self.get_state(MovementProductCatalogDetailedViewState)
        self.is_product_dialog_view_mode = True
        self.current_product_catalog_index = index
        view_state.set_item(self.item.movement.products_catalog[index])
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.VIEW
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def add_product_catalog_dialog_open(self):
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        self.is_product_dialog_view_mode = False
        self.current_product_catalog_index = -1
        form_state.clear()
        form_state.set_exclude_products_catalog_list(
            [
                pc.product.id
                for pc in self.item.movement.products_catalog
                if not pc.product.no_fixed_capacity
            ]
        )
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EDIT
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def edit_product_catalog_dialog(self):
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        self.is_product_dialog_view_mode = False
        form_state.set_item(
            self.item.movement.products_catalog[self.current_product_catalog_index]
        )
        form_state.set_exclude_products_catalog_list(
            [
                pc.product.id
                for i, pc in enumerate(self.item.movement.products_catalog)
                if i != self.current_product_catalog_index and not pc.product.no_fixed_capacity
            ]
        )
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EDIT
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def on_save_product_catalog_dialog(self):
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        if form_state.has_errors:
            return
        item = form_state.item
        if self.current_product_catalog_index > -1:
            self.item.movement.products_catalog[self.current_product_catalog_index] = item
        else:
            self.item.movement.products_catalog.append(item)
        self._recompute_total()
        self.is_open_product_catalog_dialog = False

    def _after_create_supplier(self, new_id: int):
        self.item.id_supplier = new_id
        self.lookup_set_value("supplier", new_id)

    def _after_create_owner(self, new_id: int):
        self._load_owners()
        self.item.movement.id_destination_owner = new_id

    def _after_create_payment_type(self, new_id: int):
        self._load_payment_types()
        self.item.id_payment_type = new_id

    def _after_create_nds_rate(self, new_id: int):
        self._load_nds_rates()
        self.item.id_nds_rate = new_id
        self._recompute_total()

    def _after_create_storage(self, new_id: int):
        self.item.movement.id_destination_storage = new_id
        self.lookup_set_value("destination_storage", new_id)

    async def _reset_for_continue(self):
        m = self.item.movement
        keep = dict(
            date=m.date,
            id_supplier=self.item.id_supplier,
            id_destination_storage=m.id_destination_storage,
            id_destination_owner=m.id_destination_owner,
            id_payment_type=self.item.id_payment_type,
            id_nds_rate=self.item.id_nds_rate,
            flag_nds=self.item.flag_nds,
            dollar_rate=self.item.dollar_rate,
            status=m.status,
        )
        self.item = Posting(
            id_payment_type=keep["id_payment_type"],
            id_supplier=keep["id_supplier"],
            flag_nds=keep["flag_nds"],
            id_nds_rate=keep["id_nds_rate"],
            dollar_rate=keep["dollar_rate"],
            invoice_number=None,
            movement=Movement(
                id_destination_storage=keep["id_destination_storage"],
                id_destination_owner=keep["id_destination_owner"],
                date=keep["date"],
                comment="",
                status=keep["status"],
                type=MovementsType.POSTING,
                total_cost=0.0,
                products_catalog=[],
            ),
        )
        self.current_product_catalog_index = -1
        self.is_open_product_catalog_dialog = False
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EMPTY
        self._load_all_lookups()
        self._init_lookup_slots()
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        form_state.clear()
        self._recompute_total()

    @rx.event
    async def add_one(self, keep: bool = False):
        if not self.has_permission(Action.POSTINGS_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item.movement.id_destination_storage <= 0:
            yield rx.toast.error("Не обрано склад призначення!")
            return
        if self.item.movement.id_destination_owner <= 0:
            yield rx.toast.error("Не обрано власника призначення!")
            return
        self.item.invoice_number = PostingService.normalize_invoice_number(self.item.invoice_number)
        if PostingService().is_invoice_number_exists(self.item.invoice_number):
            yield rx.toast.error("Оприбуткування з таким номером накладної вже існує!")
            return
        self.item.movement.id_user = self.user.login

        for pc in self.item.movement.products_catalog:
            for product in pc.products:
                product.id_storage = self.item.movement.id_destination_storage
                product.id_owner = self.item.movement.id_destination_owner

        try:
            created = PostingService().add_one(self.item, self.user.login)
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        if keep:
            await self._reset_for_continue()
            yield rx.toast.success("Оприбуткування успішно додано!")
            return
        yield rx.toast.success("Оприбуткування успішно додано!")
        yield ListPostingState.on_load()
        yield rx.redirect(f"{routes.MOVEMENT_POSTINGS_VIEW_ID}{created.id}", replace=True)


class EditPostingState(_PostingLookupsMixin, FullEditMixin, LookupMixin, AppState):
    MOVEMENT_TYPE = MovementsType.POSTING

    class ProductCatalogDialogPages:
        EDIT = "edit"
        VIEW = "view"
        EMPTY = "empty"

    item: Optional[Posting] = None
    in_process: bool = True
    current_product_catalog_index: int = -1

    is_open_product_catalog_dialog: bool = False
    product_catalog_dialog_page: str = ""
    is_product_dialog_view_mode: bool = False
    _keep_product_dialog_posting_id: int = -1
    removed_line_ids: List[int] = []

    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.POSTINGS_EDIT)
        if guard is not None:
            yield guard
            return

        self.in_process = True
        self._load_all_lookups()

        self.item = PostingService().get_by_id_with_all_relationship(int(id))
        if self.item is None:
            self.in_process = False
            yield rx.redirect(routes.MOVEMENT_POSTINGS)
            yield rx.toast.error("Запис не знайдено!")
            return

        self.lookup_init_slot(
            "supplier",
            "supplier",
            selected_id=self.item.id_supplier or "",
        )
        self.lookup_init_slot(
            "destination_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.item.movement.id_destination_storage,
        )

        if (
            self._keep_product_dialog_posting_id == int(id)
            and self.is_open_product_catalog_dialog
            and self.product_catalog_dialog_page == self.ProductCatalogDialogPages.VIEW
            and 0 <= self.current_product_catalog_index < len(self.item.movement.products_catalog)
        ):
            self._keep_product_dialog_posting_id = -1
            view_state = await self.get_state(MovementProductCatalogDetailedViewState)
            view_state.set_item(
                self.item.movement.products_catalog[self.current_product_catalog_index]
            )
        else:
            self._keep_product_dialog_posting_id = -1
            self.is_open_product_catalog_dialog = False
            self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EMPTY
            self.current_product_catalog_index = -1

        self._load_editability(self.item.id)
        self.removed_line_ids = []
        self.in_process = False

    @rx.var
    def id_destination_storage(self) -> str:
        return str(self.item.movement.id_destination_storage) if self.item is not None else ""

    @rx.var
    def id_destination_owner(self) -> str:
        return str(self.item.movement.id_destination_owner) if self.item is not None else ""

    @rx.var
    def id_supplier(self) -> str:
        if self.item is None or self.item.id_supplier is None:
            return NONE_VALUE
        return str(self.item.id_supplier)

    @rx.var
    def status(self) -> str:
        return movements_status_list[self.item.movement.status] if self.item is not None else ""

    @rx.var
    def id_payment_type(self) -> str:
        if self.item is None or self.item.id_payment_type is None:
            return NONE_VALUE
        return str(self.item.id_payment_type)

    @rx.var
    def flag_nds(self) -> str:
        return str(self.item.flag_nds) if self.item is not None else "False"

    @rx.var
    def dollar_rate(self) -> str:
        return str(self.item.dollar_rate) if self.item is not None else "0.0"

    @rx.var
    def id_nds_rate(self) -> str:
        if self.item is None or self.item.id_nds_rate is None:
            return ""
        return str(self.item.id_nds_rate)

    @rx.var
    def invoice_number(self) -> str:
        if self.item is None or self.item.invoice_number is None:
            return ""
        return self.item.invoice_number

    @rx.var
    def subtotal_display(self) -> str:
        return _format_money(self._nds_split()[0])

    @rx.var
    def nds_amount_display(self) -> str:
        return _format_money(self._nds_split()[1])

    @rx.var
    def total_display(self) -> str:
        return _format_money(self._nds_split()[2])

    @rx.var
    def editable_statuses(self) -> List[str]:
        return [
            status
            for index, status in enumerate(movements_status_list)
            if index != MovementsStatus.CANCELED
        ]

    @rx.var
    def item_movement_products_catalog_list(
        self,
    ) -> List[Tuple[int, MovementProductsCatalog, str, str, str, str]]:
        if self.item is None:
            return []
        return [
            (
                index,
                pc,
                _format_money(pc.price),
                _format_money(_line_cost(pc)),
                _residual_label(pc),
                _qty_label(pc),
            )
            for index, pc in enumerate(self.item.movement.products_catalog)
        ]

    @rx.var
    def has_item_movement_products_catalog(self) -> bool:
        return self.item is not None and len(self.item.movement.products_catalog) > 0

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "supplier":
            self.on_change_id_supplier(item_id)
        elif slot == "destination_storage":
            self.on_change_id_destination_storage(item_id)

    @rx.event
    def on_change_id_destination_storage(self, value: str):
        if self.item is not None and self.can_edit_full and value.lstrip("-").isdigit():
            self.item.movement.id_destination_storage = int(value)

    @rx.event
    def on_change_id_destination_owner(self, value: str):
        if self.item is not None and self.can_edit_full and value.lstrip("-").isdigit():
            self.item.movement.id_destination_owner = int(value)

    @rx.event
    def on_change_id_supplier(self, value: str):
        if self.item is not None and self.can_edit_full:
            self.item.id_supplier = _parse_optional_fk(value)

    @rx.event
    def on_change_status(self, value: str):
        if self.item is None:
            return
        for index, status_text in enumerate(movements_status_list):
            if status_text == value:
                self.item.movement.status = index
                return

    @rx.event
    def on_change_id_payment_type(self, value: str):
        if self.item is not None and self.can_edit_full:
            self.item.id_payment_type = _parse_optional_fk(value)

    @rx.event
    def on_change_flag_nds(self, value: bool):
        if self.item is None or not self.can_edit_full:
            return
        self.item.flag_nds = value
        self._recompute_total()

    @rx.event
    def on_change_id_nds_rate(self, value: str):
        if self.item is None:
            return
        self.item.id_nds_rate = _parse_optional_fk(value)
        self._recompute_total()

    @rx.event
    def on_change_invoice_number(self, value: str):
        if self.item is not None:
            self.item.invoice_number = value if value != "" else None

    @rx.event
    def on_change_dollar_rate(self, value: str):
        if self.item is None or not self.can_edit_full:
            return
        try:
            self.item.dollar_rate = float(value)
        except ValueError:
            self.item.dollar_rate = 0.0

    @rx.event
    def on_change_date(self, value: str):
        if self.item is not None and self.can_edit_full:
            self.item.movement.date = value

    @rx.event
    def on_change_comment(self, value: str):
        if self.item is not None:
            self.item.movement.comment = value

    @rx.event
    async def view_product_catalog_dialog(self, index: int):
        if self.item is None:
            return
        view_state = await self.get_state(MovementProductCatalogDetailedViewState)
        self.is_product_dialog_view_mode = True
        self.current_product_catalog_index = index
        view_state.set_item(self.item.movement.products_catalog[index])
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.VIEW
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def add_product_catalog_dialog_open(self):
        if self.item is None or not self.can_edit_full:
            return
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        self.is_product_dialog_view_mode = False
        self.current_product_catalog_index = -1
        form_state.clear()
        form_state.set_exclude_products_catalog_list(
            [
                pc.product.id
                for pc in self.item.movement.products_catalog
                if not pc.product.no_fixed_capacity
            ]
        )
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EDIT
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def edit_product_catalog_dialog(self):
        if self.item is None or not self.can_edit_full:
            return
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        self.is_product_dialog_view_mode = False
        form_state.set_item(
            self.item.movement.products_catalog[self.current_product_catalog_index]
        )
        form_state.set_exclude_products_catalog_list(
            [
                pc.product.id
                for i, pc in enumerate(self.item.movement.products_catalog)
                if i != self.current_product_catalog_index and not pc.product.no_fixed_capacity
            ]
        )
        self.product_catalog_dialog_page = self.ProductCatalogDialogPages.EDIT
        self.is_open_product_catalog_dialog = True

    @rx.event
    async def edit_product_catalog_dialog_from_row(self, index: int):
        self.current_product_catalog_index = index
        await self.edit_product_catalog_dialog()

    @rx.event
    async def on_save_product_catalog_dialog(self):
        if self.item is None or not self.can_edit_full:
            return
        form_state = await self.get_state(MovementProductCatalogAddEditFormState)
        if form_state.has_errors:
            return
        item = form_state.item
        if self.current_product_catalog_index > -1:
            self.item.movement.products_catalog[self.current_product_catalog_index] = item
        else:
            self.item.movement.products_catalog.append(item)
        self._recompute_total()
        self.is_open_product_catalog_dialog = False

    @rx.event
    def on_close_product_catalog_dialog(self):
        self.is_open_product_catalog_dialog = False

    @rx.event
    def delete_product_catalog_row(self, index: int):
        if self.item is None or not self.can_edit_full:
            return rx.toast.error("У Вас немає дозволу на редагування переліку ТМЦ!")
        if index < 0 or index >= len(self.item.movement.products_catalog):
            return
        pc = self.item.movement.products_catalog[index]
        if pc.id is not None and pc.id > 0:
            self.removed_line_ids.append(pc.id)
        del self.item.movement.products_catalog[index]
        self._recompute_total()
        return rx.toast.info("Позицію прибрано з переліку — збережіть, щоб застосувати.")

    @rx.event
    def edit_one(self):
        if not self.has_permission(Action.POSTINGS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            yield rx.toast.error("Запис не завантажено!")
            return
        if self.item.movement.id_destination_storage <= 0:
            yield rx.toast.error("Не обрано склад призначення!")
            return
        if self.item.movement.id_destination_owner <= 0:
            yield rx.toast.error("Не обрано власника призначення!")
            return
        self.item.invoice_number = PostingService.normalize_invoice_number(self.item.invoice_number)
        if PostingService().is_invoice_number_exists(self.item.invoice_number, exclude_id=self.item.id):
            yield rx.toast.error("Оприбуткування з таким номером накладної вже існує!")
            return
        self.item.movement.id_user = self.user.login

        for pc in self.item.movement.products_catalog:
            for product in pc.products:
                product.id_storage = self.item.movement.id_destination_storage
                product.id_owner = self.item.movement.id_destination_owner

        try:
            updated = PostingService().edit_one(
                self.item,
                self.user.login,
                reason=self.edit_reason,
                removed_line_ids=list(self.removed_line_ids),
            )
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        self.removed_line_ids = []
        yield rx.toast.success("Оприбуткування успішно змінено!")
        yield ListPostingState.on_load()
        yield rx.redirect(f"{routes.MOVEMENT_POSTINGS_VIEW_ID}{updated.id}", replace=True)


class ViewPostingState(CancelWithReasonMixin, AuditHistoryMixin, AppState):
    HISTORY_TABLE = "postings"
    HISTORY_ACTION = Action.POSTINGS_HISTORY
    HISTORY_DETAIL_ACTION = Action.POSTINGS_HISTORY_DETAIL
    CANCEL_EVENT_NAME = "on_click_delete"

    item: Posting = _empty_posting()
    in_process: bool = True

    dialog_open: bool = False
    current_product_catalog_index: int = -1
    _keep_product_dialog_posting_id: int = -1

    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(Action.POSTINGS_VIEW)
        if guard is not None:
            yield guard
            return
        if not id or not str(id).strip().isdigit():
            return
        self.in_process = True
        item = PostingService().get_by_id_with_all_relationship(int(id))
        if item is None:
            self.in_process = False
            yield rx.redirect(routes.MOVEMENT_POSTINGS)
            yield rx.toast.error("Запис не знайдено!")
            return
        self.item = item

        if (
            self._keep_product_dialog_posting_id == self.item.id
            and self.dialog_open
            and 0 <= self.current_product_catalog_index < len(self.item.movement.products_catalog)
        ):
            self._keep_product_dialog_posting_id = -1
            view_state = await self.get_state(MovementProductCatalogDetailedViewState)
            view_state.set_item(
                self.item.movement.products_catalog[self.current_product_catalog_index]
            )
        else:
            self._keep_product_dialog_posting_id = -1
            self.dialog_open = False
            self.current_product_catalog_index = -1

        list_id_products = [
            product.id
            for pc in self.item.movement.products_catalog
            for product in pc.products
        ]
        self._load_history(self.item.id)
        self._restore_or_reset_conflict_dialog(
            self.item.id,
            list_id_products,
            is_canceled=False,
        )
        self.in_process = False

    @rx.event
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.MOVEMENT_POSTINGS_EDIT_ID + str(self.item.id))

    @rx.var
    def item_status(self) -> str:
        return movements_status_list[self.item.movement.status]

    @rx.var
    def supplier_title(self) -> str:
        return self.item.supplier.title if self.item.supplier is not None else NONE_LABEL

    @rx.var
    def payment_type_title(self) -> str:
        return self.item.payment_type.title if self.item.payment_type is not None else NONE_LABEL

    @rx.var
    def destination_owner_title(self) -> str:
        return (
            self.item.movement.destination_owner.title
            if self.item.movement.destination_owner is not None
            else "—"
        )

    @rx.var
    def destination_storage_title(self) -> str:
        return (
            self.item.movement.destination_storage.title
            if self.item.movement.destination_storage is not None
            else "—"
        )

    @rx.var
    def item_movement_products_catalog_list(
        self,
    ) -> List[Tuple[int, MovementProductsCatalog, str, str, str, str]]:
        return [
            (
                index,
                pc,
                _format_money(pc.price),
                _format_money(_line_cost(pc)),
                _residual_label(pc),
                _qty_label(pc),
            )
            for index, pc in enumerate(self.item.movement.products_catalog)
        ]

    @rx.var
    def nds_rate_title(self) -> str:
        if self.item.nds_rate is not None:
            return f"{self.item.nds_rate.title} ({self.item.nds_rate.rate}%)"
        return "—"

    @rx.var
    def invoice_number(self) -> str:
        return self.item.invoice_number if self.item.invoice_number is not None else ""

    def _nds_split(self) -> Tuple[float, float, float]:
        lines = [
            line
            for pc in self.item.movement.products_catalog
            for line in _admission_unit_lines(pc)
        ]
        rate = self.item.nds_rate.rate if self.item.nds_rate is not None else 0.0
        return admission_nds_split(lines, rate, self.item.flag_nds)

    @rx.var
    def subtotal_display(self) -> str:
        return _format_money(self._nds_split()[0])

    @rx.var
    def nds_amount_display(self) -> str:
        return _format_money(self._nds_split()[1])

    @rx.var
    def total_display(self) -> str:
        return _format_money(self._nds_split()[2])

    @rx.event
    async def on_change_dialog_open(self, index: int):
        view_state = await self.get_state(MovementProductCatalogDetailedViewState)
        self.current_product_catalog_index = index
        view_state.set_item(self.item.movement.products_catalog[index])
        self.dialog_open = True

    @rx.event
    def close_dialog(self):
        self.dialog_open = False
        self.current_product_catalog_index = -1

    @rx.event
    def on_click_delete(self):
        if not self.has_permission(Action.POSTINGS_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            yield rx.toast.error("Не обрано запис для видалення!")
            return

        list_id_products: List[int] = [
            product.id
            for pc in self.item.movement.products_catalog
            for product in pc.products
        ]

        related_movements = MovementService().get_with_products_from_id(list_id_products, self.item.id)
        if related_movements:
            self.cancel_conflict_movements = related_movements
            self.is_cancel_conflict_dialog_open = True
            yield rx.toast.error("Видалення неможливе: товар бере участь у пізніших рухах!")
            return

        try:
            PostingService().delete_one(self.item.id, self.user.login, reason=self.cancel_reason)
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        yield rx.toast.success("Оприбуткування успішно видалено!")
        yield rx.redirect(routes.MOVEMENT_POSTINGS)
