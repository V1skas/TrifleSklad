from typing import Dict, List, Optional, Tuple

import reflex as rx

import TrifleSklad.routes as routes
from TrifleSklad.actions import Action as ActionEnum
from TrifleSklad.dao_legacy import (
    IssueDAO,
    SaleDAO,
)
from TrifleSklad.declared import (
    MovementsStatus,
    MovementsType,
    RequestStatus,
    StorageType,
    format_amount,
    format_request_qty,
    measure_unit,
    movements_type_list,
    request_status_list,
)
from TrifleSklad.models import (
    Issue,
    Movement,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
    Request,
    RequestProductsCatalog,
)
from TrifleSklad.movement.products.backend import ProductsMovementListState
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.product import ProductService
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.request import RequestService
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin
from TrifleSklad.utils.clock import now_local

# Типи заявки, які підтримуються (відділи/площадки = виды видачі).
REQUEST_TYPE_OPTIONS = [
    (str(MovementsType.ISSUE), movements_type_list[MovementsType.ISSUE]),
    (str(MovementsType.SALE), movements_type_list[MovementsType.SALE]),
]

UnitDetailRow = Tuple[int, str, str, str, str]


def build_unit_detail_row(
    product: Product, catalog: Optional[ProductCatalog] = None
) -> UnitDetailRow:
    """Рядок деталізації конкретної одиниці ТМЦ для вкладеної таблиці:
    (id, серійний номер або «—», залишок або «—», склад, власник)."""
    cat = catalog or product.product_catalog
    serial = (
        product.serial_number
        if ((cat is not None and cat.uniq) or product.serial_number) and product.serial_number
        else "—"
    )
    if cat is not None and cat.divisible:
        m_unit = measure_unit(True, cat.unit, cat.capacity_unit)
        unit_str = f" {m_unit}" if m_unit else ""
        remain = f"{format_amount(product.count or 0)}{unit_str}"
    else:
        remain = "—"
    storage_title = product.storage.title if product.storage is not None else "—"
    owner_title = product.owner.title if product.owner is not None else "—"
    return (int(product.id), serial, remain, storage_title, owner_title)


def build_units_badge_label(unit_rows: List[UnitDetailRow]) -> str:
    """Короткий підпис для комірки «Конкретне ТМЦ» у таблиці позицій:
    напр. «2 од. (Склад №1 • Власник)» або «—»."""
    if not unit_rows:
        return "—"
    first_storage = unit_rows[0][3]
    first_owner = unit_rows[0][4]
    return f"{len(unit_rows)} од. ({first_storage} • {first_owner})"


def format_request_unit_label(
    product: Product, catalog: Optional[ProductCatalog] = None
) -> str:
    """Текстовий опис конкретної одиниці ТМЦ для таблиць і селектора заявки:
    ID, серійний номер (для унікального), залишок (для подільного), склад і власник."""
    cat = catalog or product.product_catalog
    parts = [f"ID {product.id}"]
    if (cat is not None and cat.uniq) or product.serial_number:
        parts.append(f"s/n: {product.serial_number or '—'}")
    if cat is not None and cat.divisible:
        m_unit = measure_unit(True, cat.unit, cat.capacity_unit)
        unit_str = f" {m_unit}" if m_unit else ""
        parts.append(f"залишок: {format_amount(product.count or 0)}{unit_str}")
    base = ", ".join(parts)
    storage_title = product.storage.title if product.storage is not None else None
    owner_title = product.owner.title if product.owner is not None else None
    if storage_title or owner_title:
        return f"{base} ({storage_title or '—'} / {owner_title or '—'})"
    return base


def format_request_units_summary(
    products: Optional[List[Product]], catalog: Optional[ProductCatalog] = None
) -> str:
    """Зведений рядок конкретних одиниць ТМЦ позиції заявки (або «—», якщо не задані)."""
    if not products:
        return "—"
    ordered = sorted(products, key=lambda p: p.id or 0)
    return "; ".join(format_request_unit_label(u, catalog) for u in ordered)


def format_request_position_qty_with_units(pc: RequestProductsCatalog) -> str:
    """Кількість за позицією заявки + (за наявності) перелік конкретних одиниць ТМЦ."""
    unit = (
        measure_unit(pc.product.divisible, pc.product.unit, pc.product.capacity_unit)
        if pc.product is not None
        else ""
    )
    qty = format_request_qty(pc.count, pc.part_amount, unit)
    if pc.products:
        return f"{qty} [{format_request_units_summary(pc.products, pc.product)}]"
    return qty


def prefill_movement_from_request(
    request: Request,
    products_state: Optional[ProductsMovementListState],
    target_storage_id: Optional[int] = None,
    target_owner_id: Optional[int] = None,
) -> Tuple[Optional[int], Optional[int]]:
    """Підставляє конкретні одиниці ТМЦ із заявки у віджет руху `ProductsMovementListState`.

    Якщо `target_storage_id` / `target_owner_id` не передано — визначає їх за першою
    активною складською одиницею ТМЦ у заявці. Повертає `(storage_id, owner_id)` або
    `(None, None)`, якщо в заявці немає активних конкретних одиниць."""
    active_units: List[Product] = []
    for pc in request.products_catalog or []:
        for u in sorted(pc.products or [], key=lambda p: p.id or 0):
            if u.is_deleted:
                continue
            if u.storage is not None and (
                u.storage.is_deleted or u.storage.type != StorageType.WAREHOUSE
            ):
                continue
            u.product_catalog = pc.product
            active_units.append(u)

    if target_storage_id is None or target_owner_id is None:
        if not active_units:
            if products_state is not None:
                products_state.items = []
                products_state.split_mode = {}
                products_state.split_amount = {}
            return None, None
        first = active_units[0]
        if target_storage_id is None:
            target_storage_id = first.id_storage
        if target_owner_id is None:
            target_owner_id = first.id_owner

    if products_state is not None:
        products_state.filter_by_storage = (
            target_storage_id if target_storage_id is not None and target_storage_id > 0 else -1
        )
        products_state.filter_by_owner = (
            target_owner_id if target_owner_id is not None and target_owner_id > 0 else -1
        )
        prefilled_items: List[Product] = []
        seen_ids = set()
        split_mode: Dict[int, bool] = {}
        split_amount: Dict[int, str] = {}

        for pc in request.products_catalog or []:
            pc_units: List[Product] = []
            for u in sorted(pc.products or [], key=lambda p: p.id or 0):
                if u.is_deleted or u.id in seen_ids:
                    continue
                if u.storage is not None and (
                    u.storage.is_deleted or u.storage.type != StorageType.WAREHOUSE
                ):
                    continue
                if u.id_storage == target_storage_id and u.id_owner == target_owner_id:
                    u.product_catalog = pc.product
                    pc_units.append(u)
                    seen_ids.add(u.id)

            for u in pc_units:
                prefilled_items.append(u)
                if pc.product is not None and pc.product.divisible:
                    split_mode[u.id] = False
                    split_amount[u.id] = ""
                products_state.excluded.setdefault(u.id, False)
                if pc.product is not None:
                    cid = pc.product.id
                    products_state.prices.setdefault(cid, "")
                    if pc.product.uniq and cid not in products_state.serial_range_from:
                        products_state.serial_mask[cid] = ""
                        products_state.serial_range_from[cid] = "1"
                        products_state.serial_range_to[cid] = "1"
                        products_state.serial_range_hex[cid] = False

            if (
                pc_units
                and pc.part_amount is not None
                and pc.part_amount > 0
                and pc.product is not None
                and pc.product.divisible
                and not pc.product.no_fixed_capacity
            ):
                last_unit = pc_units[-1]
                if 1 <= pc.part_amount < (last_unit.count or 0):
                    split_mode[last_unit.id] = True
                    split_amount[last_unit.id] = str(pc.part_amount)

        products_state.items = prefilled_items
        products_state.split_mode = split_mode
        products_state.split_amount = split_amount

    return target_storage_id, target_owner_id


class ListRequestsState(AppState):
    items: List[Request] = []

    _current_page: int = 1
    _all_pages: int = 1
    _limit: int = 20

    is_filter_open: bool = False
    selected_statuses: List[int] = [RequestStatus.NEW]

    can_see_all: bool = False

    @rx.var
    def has_items(self) -> bool:
        return len(self.items) > 0

    @rx.var
    def get_items(self) -> List[Tuple[int, Request]]:
        return [(index, item) for index, item in enumerate(self.items)]

    @rx.var
    def get_current_page(self) -> str:
        return str(self._current_page)

    @rx.var
    def get_all_pages(self) -> str:
        return str(self._all_pages)

    @rx.var
    def statuses_for_filter(self) -> List[Tuple[int, str, bool]]:
        return [
            (index, name, index in self.selected_statuses)
            for index, name in enumerate(request_status_list)
        ]

    @rx.var
    def status_titles(self) -> List[str]:
        return request_status_list

    @rx.var
    def type_titles(self) -> dict:
        return movements_type_list

    def _reload(self):
        author = None if self.can_see_all else self.user.login
        self._all_pages, self.items = RequestService().get_paginated(
            self._current_page, self._limit, self.selected_statuses, author
        )

    @rx.event
    def on_load(self):
        guard = self.access_guard_any(ActionEnum.REQUESTS_LIST, ActionEnum.REQUESTS_CREATE)
        if guard is not None:
            yield guard
            return
        self.can_see_all = self.has_permission(ActionEnum.REQUESTS_LIST)
        self._limit = SettingsService.get_int("default_page_size")
        self._current_page = 1
        self.is_filter_open = False
        self.selected_statuses = [RequestStatus.NEW]
        self._reload()

    @rx.event
    def toggle_filter(self):
        self.is_filter_open = not self.is_filter_open

    @rx.event
    def set_status(self, index: int, checked: bool):
        if checked and index not in self.selected_statuses:
            self.selected_statuses = self.selected_statuses + [index]
        elif not checked and index in self.selected_statuses:
            self.selected_statuses = [s for s in self.selected_statuses if s != index]
        # Застосовується одразу зі зміною (окремої кнопки «Застосувати» немає).
        self._current_page = 1
        self._reload()

    @rx.event
    def reset_filters(self):
        self.selected_statuses = [RequestStatus.NEW]
        self._current_page = 1
        self._reload()

    @rx.event
    def current_page_increment(self):
        if self._current_page + 1 <= self._all_pages:
            self._current_page += 1
            self._reload()

    @rx.event
    def current_page_decrement(self):
        if self._current_page > 1:
            self._current_page -= 1
            self._reload()

    @rx.event
    def on_change_current_page(self, value: str):
        if value != "" and value.isdigit() and 0 < int(value) <= self._all_pages:
            self._current_page = int(value)
            self._reload()

    @rx.event
    def on_click_add(self):
        return rx.redirect(routes.CATALOG_REQUESTS_ADD)


class _RequestFormState(LookupMixin, rx.State, mixin=True):
    """Спільна логіка форм заявки (додавання/редагування): тип, отримувач,
    призначення, коментар і перелік позицій каталогу."""

    request_type: str = str(MovementsType.ISSUE)
    id_responsible: str = ""
    id_destination_storage: str = ""
    comment: str = ""

    list_categories: List[Tuple[str, str]] = []
    filter_catalog_category: str = "all"
    # довідник характеристик каталогу: id -> (divisible, capacity, unit, uniq)
    _catalog_info: Dict[int, Tuple[bool, float, str, bool]] = {}
    _catalog_titles: Dict[int, str] = {}

    new_position_catalog: str = ""
    new_position_count: str = "1"
    new_position_part: str = ""
    search_unit: str = ""
    unit_filter_storage: str = "all"
    unit_filter_owner: str = "all"
    # доступні складські одиниці: (unit_id, serial_display, remain_label, count_int, max_int, storage_id, storage_title, owner_id, owner_title)
    available_units: List[Tuple[int, str, str, int, int, int, str, int, str]] = []
    new_position_unit_ids: List[int] = []

    locked_storage_id: int = -1
    locked_storage_title: str = ""
    locked_owner_id: int = -1
    locked_owner_title: str = ""

    is_position_dialog_open: bool = False
    # позиції: (catalog_id, title, count, part, [unit_ids], units_badge, [UnitDetailRow])
    positions: List[Tuple] = []
    expanded_positions: Dict[int, bool] = {}

    def _init_form_lookup_slots(self):
        self.lookup_init_slot(
            "responsible",
            "worker",
            selected_id=self.id_responsible,
        )
        self.lookup_init_slot(
            "destination_storage",
            "storage",
            filters={
                "type_in": [StorageType.TECHNICAL_SITE, StorageType.DEPARTMENT]
            },
            selected_id=self.id_destination_storage,
        )
        cat_filters = (
            {"category_id": self.filter_catalog_category}
            if self.filter_catalog_category not in ("", "all", LOOKUP_ALL)
            else {}
        )
        self.lookup_init_slot(
            "catalog_position",
            "product_catalog",
            filters=cat_filters,
            selected_id=self.new_position_catalog,
        )

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "responsible":
            self.id_responsible = item_id
        elif slot == "destination_storage":
            self.id_destination_storage = item_id
        elif slot == "catalog_position":
            return self.set_new_position_catalog(item_id)

    def _load_form_lists(self):
        categories = ProductCategoryService().get_list_items()
        self.list_categories = sorted(
            [(c.title, str(c.id)) for c in categories],
            key=lambda c: c[0].lower(),
        )
        self._catalog_info = {}
        self._catalog_titles = {}
        self._init_form_lookup_slots()

    def _recompute_source_lock(self):
        """Визначає зафіксовані склад і власника за вже доданими в заявку
        або обраними в поточному діалозі конкретними одиницями ТМЦ."""
        # 1. Перевіряємо вже додані позиції заявки
        for pos in self.positions:
            unit_ids = pos[4] if len(pos) > 4 and pos[4] else []
            if unit_ids:
                first_product = ProductService().get_available_on_warehouses_by_catalog(
                    pos[0], include_ids=[unit_ids[0]]
                )
                target = next((u for u in first_product if u.id == unit_ids[0]), None)
                if target is not None:
                    self.locked_storage_id = target.id_storage
                    self.locked_storage_title = (
                        target.storage.title if target.storage is not None else "—"
                    )
                    self.locked_owner_id = target.id_owner
                    self.locked_owner_title = (
                        target.owner.title if target.owner is not None else "—"
                    )
                    self.unit_filter_storage = str(self.locked_storage_id)
                    self.unit_filter_owner = str(self.locked_owner_id)
                    return

        # 2. Перевіряємо обрані одиниці у відкритому діалозі
        if self.new_position_unit_ids:
            first_uid = self.new_position_unit_ids[0]
            found = next(
                (u for u in self.available_units if u[0] == first_uid), None
            )
            if found is not None:
                self.locked_storage_id = found[5]
                self.locked_storage_title = found[6]
                self.locked_owner_id = found[7]
                self.locked_owner_title = found[8]
                self.unit_filter_storage = str(self.locked_storage_id)
                self.unit_filter_owner = str(self.locked_owner_id)
                return

        # 3. Якщо конкретних одиниць ніде немає — фіксацію знято
        self.locked_storage_id = -1
        self.locked_storage_title = ""
        self.locked_owner_id = -1
        self.locked_owner_title = ""

    @rx.var
    def is_source_locked(self) -> bool:
        return self.locked_storage_id > 0 and self.locked_owner_id > 0

    @rx.var
    def locked_source_label(self) -> str:
        return (
            f"{self.locked_storage_title} • {self.locked_owner_title}"
            if self.is_source_locked
            else ""
        )

    @rx.var
    def catalog_category_options(self) -> List[Tuple[str, str]]:
        return [("Всі категорії", "all")] + self.list_categories

    @rx.var
    def has_available_units(self) -> bool:
        return len(self.available_units) > 0

    @rx.var
    def unit_storage_options(self) -> List[Tuple[str, str]]:
        unique = {(u[6], str(u[5])) for u in self.available_units if u[5] > 0}
        return [("Усі склади", "all")] + sorted(list(unique), key=lambda x: x[0].lower())

    @rx.var
    def unit_owner_options(self) -> List[Tuple[str, str]]:
        unique = {(u[8], str(u[7])) for u in self.available_units if u[7] > 0}
        return [("Усі власники", "all")] + sorted(list(unique), key=lambda x: x[0].lower())

    @rx.var
    def filtered_available_units(
        self,
    ) -> List[Tuple[int, str, str, int, int, str, str, bool]]:
        # Повертає: (unit_id, serial_display, remain_label, count_int, max_int, storage_title, owner_title, is_checked)
        term = self.search_unit.strip().lower()
        result = []
        for u in self.available_units:
            uid, serial, remain_lbl, cnt_int, max_int, st_id, st_title, ow_id, ow_title = u
            is_checked = uid in self.new_position_unit_ids
            if self.is_source_locked:
                if st_id != self.locked_storage_id or ow_id != self.locked_owner_id:
                    continue
            else:
                if self.unit_filter_storage != "all" and str(st_id) != self.unit_filter_storage:
                    continue
                if self.unit_filter_owner != "all" and str(ow_id) != self.unit_filter_owner:
                    continue

            if (
                term == ""
                or is_checked
                or term in str(uid)
                or term in serial.lower()
                or term in st_title.lower()
                or term in ow_title.lower()
            ):
                result.append(
                    (
                        uid,
                        serial,
                        remain_lbl,
                        cnt_int,
                        max_int,
                        st_title,
                        ow_title,
                        is_checked,
                    )
                )
        return sorted(result, key=lambda x: (not x[7], x[0]))

    @rx.var
    def has_selected_units(self) -> bool:
        return len(self.new_position_unit_ids) > 0

    @rx.var
    def selected_units_count(self) -> int:
        return len(self.new_position_unit_ids)

    @rx.var
    def is_issue_type(self) -> bool:
        return self.request_type == str(MovementsType.ISSUE)

    @rx.var
    def type_options(self) -> List[Tuple[str, str]]:
        return REQUEST_TYPE_OPTIONS

    @rx.var
    def has_positions(self) -> bool:
        return len(self.positions) > 0

    @rx.var
    def new_position_is_divisible(self) -> bool:
        if self.new_position_catalog == "":
            return False
        info = self._catalog_info.get(int(self.new_position_catalog))
        return info[0] if info is not None else False

    @rx.var
    def new_position_is_uniq(self) -> bool:
        if self.new_position_catalog == "":
            return False
        info = self._catalog_info.get(int(self.new_position_catalog))
        return info[3] if info is not None and len(info) > 3 else False

    @rx.var
    def new_position_capacity(self) -> float:
        if self.new_position_catalog == "":
            return 0
        info = self._catalog_info.get(int(self.new_position_catalog))
        return info[1] if info is not None else 0

    @rx.var
    def new_position_capacity_label(self) -> str:
        return format_amount(self.new_position_capacity)

    @rx.var
    def new_position_max_part(self) -> float:
        if len(self.new_position_unit_ids) > 0:
            last_uid = self.new_position_unit_ids[-1]
            unit_cnt = next(
                (u[3] for u in self.available_units if u[0] == last_uid),
                int(self.new_position_capacity),
            )
            return max(0, unit_cnt - 1)
        return max(0, self.new_position_capacity - 1)

    @rx.var
    def new_position_unit(self) -> str:
        if self.new_position_catalog == "":
            return ""
        info = self._catalog_info.get(int(self.new_position_catalog))
        return info[2] if info is not None else ""

    @rx.var
    def new_position_no_fixed_capacity(self) -> bool:
        # Подільний без опорної ємності (capacity == 0) — частину задати не можна,
        # заявка формується лише цілими одиницями.
        return self.new_position_is_divisible and self.new_position_capacity == 0

    @rx.var
    def positions_rows(
        self,
    ) -> List[Tuple[int, int, str, str, str, bool, bool, List[UnitDetailRow]]]:
        # (index, catalog_id, title, qty_label, units_badge, has_units, is_expanded, unit_detail_rows)
        result = []
        for index, pos in enumerate(self.positions):
            cid, title, count, part = pos[0], pos[1], pos[2], pos[3]
            unit_ids = pos[4] if len(pos) > 4 and pos[4] else []
            units_badge = pos[5] if len(pos) > 5 and pos[5] else "—"
            unit_rows = pos[6] if len(pos) > 6 and pos[6] else []
            info = self._catalog_info.get(cid)
            unit = info[2] if info is not None else ""
            is_expanded = self.expanded_positions.get(cid, False)
            result.append(
                (
                    index,
                    cid,
                    title,
                    format_request_qty(count, part, unit),
                    units_badge,
                    len(unit_ids) > 0,
                    is_expanded,
                    unit_rows,
                )
            )
        return result

    def _sync_count_from_selected_units(self):
        if len(self.new_position_unit_ids) == 0:
            return
        k = len(self.new_position_unit_ids)
        part = int(self.new_position_part) if self.new_position_part.isdigit() else 0
        if (
            self.new_position_is_divisible
            and not self.new_position_no_fixed_capacity
            and part > 0
        ):
            self.new_position_count = str(max(0, k - 1))
        else:
            self.new_position_count = str(k)

    @rx.event
    def toggle_position_expand(self, catalog_id: int):
        self.expanded_positions[catalog_id] = not self.expanded_positions.get(
            catalog_id, False
        )

    @rx.event
    def set_request_type(self, value: str):
        self.request_type = value

    @rx.event
    def set_comment(self, value: str):
        self.comment = value

    @rx.event
    def set_search_unit(self, value: str):
        self.search_unit = value

    @rx.event
    def set_unit_filter_storage(self, value: str):
        if not self.is_source_locked:
            self.unit_filter_storage = value

    @rx.event
    def set_unit_filter_owner(self, value: str):
        if not self.is_source_locked:
            self.unit_filter_owner = value

    @rx.event
    def set_filter_catalog_category(self, value: str):
        self.filter_catalog_category = value
        if "catalog_position" in self.lookup_slots:
            filters = (
                {"category_id": value}
                if value not in ("", "all", LOOKUP_ALL)
                else {}
            )
            self.lookup_update_filters(
                "catalog_position", filters, reset_selection=False
            )

    @rx.event
    def open_position_dialog(self):
        self.new_position_catalog = ""
        self.new_position_count = "1"
        self.new_position_part = ""
        self.filter_catalog_category = "all"
        if "catalog_position" in self.lookup_slots:
            self.lookup_update_filters("catalog_position", {}, reset_selection=True)
        self.search_unit = ""
        self.available_units = []
        self.new_position_unit_ids = []
        self._recompute_source_lock()
        if not self.is_source_locked:
            self.unit_filter_storage = "all"
            self.unit_filter_owner = "all"
        self.is_position_dialog_open = True

    @rx.event
    def set_position_dialog_open(self, value: bool):
        self.is_position_dialog_open = value

    @rx.event
    def set_new_position_catalog(self, value: str):
        self.new_position_catalog = value
        if (
            "catalog_position" in self.lookup_slots
            and self.lookup_slots["catalog_position"].selected_id != value
        ):
            self.lookup_set_value("catalog_position", value)
        self.new_position_count = "1"
        self.new_position_part = ""
        self.search_unit = ""
        self.new_position_unit_ids = []
        self._recompute_source_lock()
        if not self.is_source_locked:
            self.unit_filter_storage = "all"
            self.unit_filter_owner = "all"
        if value != "" and value.isdigit():
            cid = int(value)
            units = ProductService().get_available_on_warehouses_by_catalog(cid)
            info = self._catalog_info.get(cid)
            if info is None:
                cat_obj = ProductCatalogService().get_by_id(cid)
                if cat_obj is not None:
                    info = (
                        cat_obj.divisible,
                        cat_obj.capacity,
                        measure_unit(cat_obj.divisible, cat_obj.unit, cat_obj.capacity_unit),
                        cat_obj.uniq,
                    )
                    self._catalog_info[cid] = info
                    self._catalog_titles[cid] = cat_obj.title
            divisible = info[0] if info is not None else False
            capacity = info[1] if info is not None else 0
            unit_name = info[2] if info is not None else ""
            built = []
            for u in units:
                cnt = int(u.count or 0)
                if divisible:
                    if capacity > 0:
                        rem_lbl = f"{format_amount(cnt)}/{format_amount(capacity)} {unit_name}".strip()
                        max_int = max(1, int(capacity))
                        cnt_int = min(cnt, max_int)
                    else:
                        rem_lbl = f"{format_amount(cnt)}/∞ {unit_name}".strip()
                        max_int = 1
                        cnt_int = 1
                else:
                    rem_lbl = ""
                    cnt_int = 1
                    max_int = 1
                st_title = u.storage.title if u.storage is not None else "—"
                ow_title = u.owner.title if u.owner is not None else "—"
                built.append(
                    (
                        int(u.id),
                        u.serial_number or "—",
                        rem_lbl,
                        cnt_int,
                        max_int,
                        int(u.id_storage or -1),
                        st_title,
                        int(u.id_owner or -1),
                        ow_title,
                    )
                )
            self.available_units = built
        else:
            self.available_units = []

    @rx.event
    def toggle_position_unit(self, unit_id: int, checked: bool):
        if checked and unit_id not in self.new_position_unit_ids:
            target = next((u for u in self.available_units if u[0] == unit_id), None)
            if target is not None and self.is_source_locked:
                if (
                    target[5] != self.locked_storage_id
                    or target[7] != self.locked_owner_id
                ):
                    return rx.toast.error(
                        f"У цій заявці вже обрано ТМЦ зі складу «{self.locked_storage_title}» ({self.locked_owner_title})!"
                    )
            self.new_position_unit_ids = self.new_position_unit_ids + [unit_id]
        elif not checked and unit_id in self.new_position_unit_ids:
            self.new_position_unit_ids = [
                u for u in self.new_position_unit_ids if u != unit_id
            ]
        self._recompute_source_lock()
        if len(self.new_position_unit_ids) > 0:
            self._sync_count_from_selected_units()
        else:
            self.new_position_count = "1"

    @rx.event
    def toggle_position_unit_click(self, unit_id: int):
        return self.toggle_position_unit(
            unit_id, unit_id not in self.new_position_unit_ids
        )

    @rx.event
    def set_new_position_count(self, value: str):
        if len(self.new_position_unit_ids) == 0:
            self.new_position_count = value

    @rx.event
    def set_new_position_part(self, value: str):
        self.new_position_part = value
        self._sync_count_from_selected_units()

    @rx.event
    def add_position(self):
        if self.new_position_catalog == "":
            return rx.toast.error("Оберіть позицію!")
        catalog_id = int(self.new_position_catalog)
        if any(p[0] == catalog_id for p in self.positions):
            return rx.toast.error("Цю позицію вже додано!")

        info = self._catalog_info.get(catalog_id)
        divisible = info[0] if info is not None else False
        capacity = info[1] if info is not None else 0

        selected_ids = list(self.new_position_unit_ids)
        part = int(self.new_position_part) if self.new_position_part.isdigit() else 0

        if len(selected_ids) > 0:
            k = len(selected_ids)
            if divisible and capacity > 0:
                if part != 0:
                    last_uid = selected_ids[-1]
                    last_cnt = next(
                        (u[3] for u in self.available_units if u[0] == last_uid),
                        int(capacity),
                    )
                    max_part = int(last_cnt) - 1
                    if max_part < 1:
                        return rx.toast.error(
                            "Обрану одиницю ТМЦ неможливо розділити (залишок 1)!"
                        )
                    if part < 1 or part > max_part:
                        return rx.toast.error(
                            f"Частина має бути від 1 до {max_part}!"
                        )
                    count = k - 1
                else:
                    count = k
                    part = 0
            else:
                count = k
                part = 0
        else:
            count = int(self.new_position_count) if self.new_position_count.isdigit() else 0
            if divisible:
                # Без фіксованої ємності частина не застосовна — лише цілі одиниці.
                if capacity == 0:
                    part = 0
                if part != 0 and (part < 1 or (capacity > 0 and part >= capacity)):
                    return rx.toast.error(
                        f"Частина має бути від 1 до {capacity - 1}!"
                        if capacity > 0
                        else "Невірний обсяг частини!"
                    )
                if count <= 0 and part <= 0:
                    return rx.toast.error("Вкажіть кількість цілих одиниць або частину!")
                if count < 0:
                    return rx.toast.error("Невірна кількість цілих одиниць!")
            else:
                if count <= 0:
                    return rx.toast.error("Кількість має бути більше нуля!")
                part = 0

        title = self._catalog_titles.get(catalog_id, "")
        if not title:
            cat_obj = ProductCatalogService().get_by_id(catalog_id)
            if cat_obj is not None:
                title = cat_obj.title
                self._catalog_titles[catalog_id] = title
        unit_by_id = {u[0]: u for u in self.available_units}
        ordered_ids = sorted(selected_ids)
        unit_detail_rows: List[UnitDetailRow] = []
        for uid in ordered_ids:
            u = unit_by_id.get(uid)
            if u is not None:
                rem_str = f"{u[3]} {self.new_position_unit}".strip() if divisible else "—"
                unit_detail_rows.append((uid, u[1], rem_str, u[6], u[8]))
            else:
                unit_detail_rows.append((uid, "—", "—", "—", "—"))

        units_badge = build_units_badge_label(unit_detail_rows)
        self.positions = self.positions + [
            (
                catalog_id,
                title,
                count,
                part,
                ordered_ids,
                units_badge,
                unit_detail_rows,
            )
        ]
        self._recompute_source_lock()

        self.new_position_catalog = ""
        self.new_position_count = "1"
        self.new_position_part = ""
        if "catalog_position" in self.lookup_slots:
            self.lookup_set_value("catalog_position", "", "")
        self.search_unit = ""
        self.available_units = []
        self.new_position_unit_ids = []
        self.is_position_dialog_open = False

    @rx.event
    def remove_position(self, index: int):
        self.positions = [p for i, p in enumerate(self.positions) if i != index]
        self._recompute_source_lock()

    def _build_positions(self) -> List[RequestProductsCatalog]:
        return [
            RequestProductsCatalog(
                id_product_catalog=pos[0],
                count=pos[2],
                part_amount=(pos[3] or None),
            )
            for pos in self.positions
        ]

    def _build_position_units(self) -> Dict[int, List[int]]:
        result: Dict[int, List[int]] = {}
        for pos in self.positions:
            if len(pos) > 4 and pos[4]:
                result[pos[0]] = list(pos[4])
        return result

    def _validate(self) -> Optional[str]:
        if len(self.positions) == 0:
            return "Додайте хоча б одну позицію ТМЦ!"
        if self.is_issue_type and self.id_responsible == "":
            return "Для видачі оберіть отримувача!"
        if self.is_issue_type and self.id_destination_storage == "":
            return "Для видачі оберіть призначення!"
        return None


class AddRequestsState(_RequestFormState, AppState):
    @rx.event
    def on_load(self):
        guard = self.access_guard(ActionEnum.REQUESTS_CREATE)
        if guard is not None:
            yield guard
            return
        self.request_type = str(MovementsType.ISSUE)
        self.id_responsible = ""
        self.id_destination_storage = ""
        self.new_position_catalog = ""
        self.new_position_count = "1"
        self.new_position_part = ""
        self.search_unit = ""
        self.unit_filter_storage = "all"
        self.unit_filter_owner = "all"
        self.available_units = []
        self.new_position_unit_ids = []
        self.positions = []
        self.expanded_positions = {}
        self.locked_storage_id = -1
        self.locked_storage_title = ""
        self.locked_owner_id = -1
        self.locked_owner_title = ""
        self._load_form_lists()

    @rx.event
    def on_save(self):
        if not self.has_permission(ActionEnum.REQUESTS_CREATE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        error = self._validate()
        if error is not None:
            yield rx.toast.error(error)
            return

        is_issue = self.is_issue_type
        request = Request(
            type=int(self.request_type),
            id_author=self.user.login,
            id_responsible=int(self.id_responsible) if is_issue and self.id_responsible else None,
            id_destination_storage=int(self.id_destination_storage) if is_issue and self.id_destination_storage else None,
            date=now_local().date().__str__(),
            comment=self.comment or None,
            status=RequestStatus.NEW,
            products_catalog=self._build_positions(),
        )
        try:
            created = RequestService().add_one(
                request, self.user.login, position_units=self._build_position_units()
            )
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        yield rx.toast.success("Заявку успішно створено!")
        yield ListRequestsState.on_load()
        yield rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + str(created.id), replace=True)


class EditRequestsState(_RequestFormState, AppState):
    item: Optional[Request] = None

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(ActionEnum.REQUESTS_EDIT)
        if guard is not None:
            yield guard
            return
        self.item = RequestService().get_by_id_with_relationships(int(id))
        if self.item is None:
            yield rx.redirect(routes.CATALOG_REQUESTS)
            yield rx.toast.error("Заявку не знайдено!")
            return
        if self.item.status == RequestStatus.COMPLETED:
            yield rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + id)
            yield rx.toast.error("Виконану заявку не можна редагувати!")
            return

        self.request_type = str(self.item.type)
        self.id_responsible = str(self.item.id_responsible) if self.item.id_responsible else ""
        self.id_destination_storage = (
            str(self.item.id_destination_storage) if self.item.id_destination_storage else ""
        )
        self.comment = self.item.comment or ""
        self.new_position_catalog = ""
        self.filter_catalog_category = "all"
        self._load_form_lists()
        self.positions = []
        for pc in self.item.products_catalog:
            if pc.product is not None:
                self._catalog_info[pc.id_product_catalog] = (
                    pc.product.divisible,
                    pc.product.capacity,
                    measure_unit(pc.product.divisible, pc.product.unit, pc.product.capacity_unit),
                    pc.product.uniq,
                )
                self._catalog_titles[pc.id_product_catalog] = pc.product.title
            detail_rows = [
                build_unit_detail_row(u, pc.product)
                for u in sorted(pc.products or [], key=lambda p: p.id or 0)
            ]
            self.positions.append(
                (
                    pc.id_product_catalog,
                    pc.product.title,
                    pc.count,
                    pc.part_amount or 0,
                    [r[0] for r in detail_rows],
                    build_units_badge_label(detail_rows),
                    detail_rows,
                )
            )
        self.expanded_positions = {}
        self.new_position_count = "1"
        self.new_position_part = ""
        self.search_unit = ""
        self.unit_filter_storage = "all"
        self.unit_filter_owner = "all"
        self.available_units = []
        self.new_position_unit_ids = []
        self._recompute_source_lock()

    @rx.event
    def on_save(self):
        if not self.has_permission(ActionEnum.REQUESTS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            yield rx.toast.error("Заявку не завантажено!")
            return
        error = self._validate()
        if error is not None:
            yield rx.toast.error(error)
            return

        is_issue = self.is_issue_type
        form_data = {
            "id": self.item.id,
            "type": int(self.request_type),
            "id_responsible": int(self.id_responsible) if is_issue and self.id_responsible else None,
            "id_destination_storage": int(self.id_destination_storage) if is_issue and self.id_destination_storage else None,
            "comment": self.comment or None,
            "positions": [
                (
                    pos[0],
                    pos[2],
                    pos[3],
                    list(pos[4]) if len(pos) > 4 and pos[4] else [],
                )
                for pos in self.positions
            ],
        }
        try:
            updated = RequestService().edit_one(form_data, self.user.login)
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        yield rx.toast.success("Заявку успішно змінено!")
        yield ListRequestsState.on_load()
        yield rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + str(updated.id), replace=True)


class ViewRequestsState(AuditHistoryMixin, AppState):
    HISTORY_TABLE = "requests"
    HISTORY_ACTION = ActionEnum.REQUESTS_HISTORY
    HISTORY_DETAIL_ACTION = ActionEnum.REQUESTS_HISTORY_DETAIL

    item: Optional[Request] = None
    in_process: bool = True
    expanded_positions: Dict[int, bool] = {}

    @rx.var
    def type_title(self) -> str:
        return movements_type_list.get(self.item.type, "—") if self.item is not None else ""

    @rx.var
    def status_title(self) -> str:
        return request_status_list[self.item.status] if self.item is not None else ""

    @rx.var
    def comment_display(self) -> str:
        return self.item.comment if self.item is not None and self.item.comment else "—"

    @rx.var
    def is_completed(self) -> bool:
        return self.item is not None and self.item.status == RequestStatus.COMPLETED

    @rx.var
    def author_name(self) -> str:
        if self.item is None or self.item.author is None:
            return "—"
        if self.item.author.worker is not None:
            return self.item.author.worker.fio
        return self.item.author.login

    @rx.var
    def responsible_name(self) -> str:
        return self.item.responsible.fio if self.item is not None and self.item.responsible is not None else "—"

    @rx.var
    def destination_name(self) -> str:
        return (
            self.item.destination_storage.title
            if self.item is not None and self.item.destination_storage is not None
            else "—"
        )

    @rx.var
    def positions_rows(
        self,
    ) -> List[Tuple[int, str, str, str, bool, bool, List[UnitDetailRow]]]:
        if self.item is None:
            return []
        result = []
        for pc in self.item.products_catalog:
            detail_rows = [
                build_unit_detail_row(u, pc.product)
                for u in sorted(pc.products or [], key=lambda p: p.id or 0)
            ]
            is_expanded = self.expanded_positions.get(pc.id_product_catalog, False)
            result.append(
                (
                    pc.id_product_catalog,
                    pc.product.title,
                    format_request_qty(
                        pc.count,
                        pc.part_amount,
                        measure_unit(pc.product.divisible, pc.product.unit, pc.product.capacity_unit),
                    ),
                    build_units_badge_label(detail_rows),
                    len(detail_rows) > 0,
                    is_expanded,
                    detail_rows,
                )
            )
        return result

    @rx.event
    def toggle_position_expand(self, catalog_id: int):
        self.expanded_positions[catalog_id] = not self.expanded_positions.get(
            catalog_id, False
        )

    @rx.var
    def movement_link(self) -> str:
        if self.item is None or self.item.id_movement is None:
            return ""
        return routes.movement_view_url(self.item.type, self.item.id_movement)

    @rx.var
    def can_process(self) -> bool:
        return (
            self.item is not None
            and self.item.status == RequestStatus.NEW
            and self.has_permission(ActionEnum.REQUESTS_PROCESS)
        )

    @rx.event
    def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(ActionEnum.REQUESTS_VIEW)
        if guard is not None:
            yield guard
            return
        self.in_process = True
        self.expanded_positions = {}
        self.item = RequestService().get_by_id_with_relationships(int(id))
        self.in_process = False
        if self.item is None:
            yield rx.redirect(routes.CATALOG_REQUESTS)
            yield rx.toast.error("Заявку не знайдено!")
            return
        self._load_history(self.item.id)

    @rx.event
    def on_click_edit(self):
        if self.item is None:
            return
        return rx.redirect(routes.CATALOG_REQUESTS_EDIT_ID + str(self.item.id))

    @rx.event
    def on_click_process(self):
        if self.item is None:
            return
        return rx.redirect(routes.CATALOG_REQUESTS_PROCESS_ID + str(self.item.id))

    @rx.event
    def on_click_delete(self):
        if not self.has_permission(ActionEnum.REQUESTS_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            return
        try:
            RequestService().delete_one(self.item.id, self.user.login)
        except ServiceError as e:
            yield rx.toast.error(str(e))
            return
        yield rx.toast.success("Заявку видалено")
        yield ListRequestsState.on_load()
        yield rx.redirect(routes.CATALOG_REQUESTS)


class ProcessRequestsState(LookupMixin, AppState):
    """Обробка заявки оператором: формування виданого/проданого руху ТМЦ.
    Оператор обирає склад/власника (+ ціни для продажу), конкретні одиниці,
    система перевіряє відповідність позиціям заявки і створює рух, після чого
    заявка позначається виконаною та зв'язується зі створеним рухом."""

    item: Optional[Request] = None
    in_process: bool = True
    id_incoming_storage: str = ""
    id_incoming_owner: str = ""
    id_responsible: str = ""  # для продажу — відповідальний оператор

    list_owners: List[Tuple[str, str]] = []

    _products_state: Optional[ProductsMovementListState] = None
    expanded_positions: Dict[int, bool] = {}

    @rx.var
    def is_issue(self) -> bool:
        return self.item is not None and self.item.type == MovementsType.ISSUE

    @rx.var
    def type_title(self) -> str:
        return movements_type_list.get(self.item.type, "—") if self.item is not None else ""

    @rx.var
    def destination_name(self) -> str:
        return (
            self.item.destination_storage.title
            if self.item is not None and self.item.destination_storage is not None
            else "—"
        )

    @rx.var
    def responsible_name(self) -> str:
        return self.item.responsible.fio if self.item is not None and self.item.responsible is not None else "—"

    @rx.var
    def required_rows(
        self,
    ) -> List[Tuple[int, str, str, str, bool, bool, List[UnitDetailRow]]]:
        if self.item is None:
            return []
        result = []
        for pc in self.item.products_catalog:
            detail_rows = [
                build_unit_detail_row(u, pc.product)
                for u in sorted(pc.products or [], key=lambda p: p.id or 0)
            ]
            is_expanded = self.expanded_positions.get(pc.id_product_catalog, False)
            result.append(
                (
                    pc.id_product_catalog,
                    pc.product.title,
                    format_request_qty(
                        pc.count,
                        pc.part_amount,
                        measure_unit(pc.product.divisible, pc.product.unit, pc.product.capacity_unit),
                    ),
                    build_units_badge_label(detail_rows),
                    len(detail_rows) > 0,
                    is_expanded,
                    detail_rows,
                )
            )
        return result

    @rx.event
    def toggle_position_expand(self, catalog_id: int):
        self.expanded_positions[catalog_id] = not self.expanded_positions.get(
            catalog_id, False
        )

    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard(ActionEnum.REQUESTS_PROCESS)
        if guard is not None:
            yield guard
            return
        self.in_process = True
        self.expanded_positions = {}
        self.item = RequestService().get_by_id_with_relationships(int(id))
        if self.item is None:
            self.in_process = False
            yield rx.redirect(routes.CATALOG_REQUESTS)
            yield rx.toast.error("Заявку не знайдено!")
            return
        if self.item.status == RequestStatus.COMPLETED:
            self.in_process = False
            yield rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + id)
            yield rx.toast.error("Заявку вже виконано!")
            return

        self.id_incoming_storage = ""
        self.id_incoming_owner = ""
        self.id_responsible = ""
        self.list_owners = [(o.title, str(o.id)) for o in OwnerService().get_list_items()]

        self._products_state = await self.get_state(ProductsMovementListState)
        self._products_state.items = []
        await self._products_state.on_load()
        self._products_state.set_view_mode(False)
        # видача → обов'язковий s/n; продаж → ціни за позиції.
        if self.is_issue:
            self._products_state.set_require_serial(True)
        else:
            self._products_state.set_require_price(True)

        storage_id, owner_id = prefill_movement_from_request(self.item, self._products_state)
        if storage_id is not None:
            self.id_incoming_storage = str(storage_id)
        if owner_id is not None:
            self.id_incoming_owner = str(owner_id)
        self.lookup_init_slot(
            "incoming_storage",
            "storage",
            filters={"type_in": [StorageType.WAREHOUSE]},
            selected_id=self.id_incoming_storage,
        )
        self.lookup_init_slot(
            "responsible",
            "worker",
            selected_id=self.id_responsible,
        )
        self.in_process = False

    def on_lookup_selected(self, slot: str, item_id: str):
        if slot == "incoming_storage":
            self.set_id_incoming_storage(item_id)
        elif slot == "responsible":
            self.id_responsible = item_id

    def _sync_prefill_for_current_storage_owner(self):
        if self._products_state is None:
            return
        st_id = int(self.id_incoming_storage) if self.id_incoming_storage.isdigit() else -1
        ow_id = int(self.id_incoming_owner) if self.id_incoming_owner.isdigit() else -1
        self._products_state.filter_by_storage = st_id
        self._products_state.filter_by_owner = ow_id
        if self.item is not None and st_id > 0 and ow_id > 0:
            prefill_movement_from_request(self.item, self._products_state, st_id, ow_id)
        else:
            self._products_state.items = []
            self._products_state.split_mode = {}
            self._products_state.split_amount = {}

    @rx.event
    def set_id_incoming_storage(self, value: str):
        self.id_incoming_storage = value
        self._sync_prefill_for_current_storage_owner()

    @rx.event
    def set_id_incoming_owner(self, value: str):
        self.id_incoming_owner = value
        self._sync_prefill_for_current_storage_owner()

    @rx.event
    async def process(self):
        if not self.has_permission(ActionEnum.REQUESTS_PROCESS):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        if self.item is None:
            yield rx.toast.error("Заявку не завантажено!")
            return
        if self.id_incoming_storage == "":
            yield rx.toast.error("Оберіть склад!")
            return
        if self.id_incoming_owner == "":
            yield rx.toast.error("Оберіть власника!")
            return
        if not self.is_issue and self.id_responsible == "":
            yield rx.toast.error("Оберіть відповідального за продаж!")
            return
        if self._products_state is None or len(self._products_state.items) == 0:
            yield rx.toast.error("Оберіть одиниці ТМЦ!")
            return

        # Серверна перевірка типів місць: рух лише зі складу; видача — на площадку/відділ.
        if not StorageService().is_type(int(self.id_incoming_storage), StorageType.WAREHOUSE):
            yield rx.toast.error("Рух можливий лише зі складу!")
            return
        if self.is_issue and not StorageService().is_type(
            self.item.id_destination_storage, (StorageType.TECHNICAL_SITE, StorageType.DEPARTMENT)
        ):
            yield rx.toast.error("Видача можлива лише на площадку або відділ!")
            return

        ok, msg, products_list = self._products_state.resolve_movement_products()
        if not ok:
            yield rx.toast.error(msg)
            return

        # Заявка має рекомендаційний характер: відповідність обраних одиниць
        # позиціям заявки не блокує формування руху (оператор видає фактично
        # наявне). Перелік «Потрібно за заявкою» показано для довідки.

        login = self.user.login
        list_id_products = [p.id for p in products_list]

        if self.is_issue:
            movement_products_catalog = self._group_products(products_list)
            issue = Issue(
                id_recipient=self.item.id_responsible,
                movement=Movement(
                    type=MovementsType.ISSUE,
                    id_user=login,
                    id_incoming_storage=int(self.id_incoming_storage),
                    id_incoming_owner=int(self.id_incoming_owner),
                    id_destination_storage=self.item.id_destination_storage,
                    id_destination_owner=int(self.id_incoming_owner),
                    date=now_local().date().__str__(),
                    comment=self.item.comment,
                    status=MovementsStatus.CREATED,
                    total_cost=0.0,
                    products_catalog=movement_products_catalog,
                ),
            )
            flag, text, movement_id = IssueDAO.add_one(issue, login)
            if not flag:
                yield rx.toast.error(text)
                return
            serials = {p.id: p.serial_number for p in products_list}
            ProductService().update_serial_numbers(serials)
            # Видача: витратний (неунікальний) ТМЦ списується на місці (спожитий),
            # унікальний (серійний) — переміщується на призначення.
            ProductService().apply_issue_relocation(
                products_list, int(self.id_incoming_owner), int(self.item.id_destination_storage)
            )
        else:
            prices = self._products_state.get_prices()
            positions = {p.id_product_catalog for p in products_list}
            for catalog_id in positions:
                if prices.get(catalog_id, 0.0) <= 0:
                    yield rx.toast.error("Вкажіть вартість для кожної позиції!")
                    return
            form_data = {
                "id_responsible": int(self.id_responsible),
                "date": now_local().date().__str__(),
                "id_incoming_storage": int(self.id_incoming_storage),
                "id_incoming_owner": int(self.id_incoming_owner),
                "status": MovementsStatus.CREATED,
                "comment": self.item.comment,
                "movement_products_list": products_list,
                "prices": prices,
                "id_user": login,
            }
            flag, text, movement_id = SaleDAO.add_one(form_data, login)
            if not flag:
                yield rx.toast.error(text)
                return
            serials = {p.id: p.serial_number for p in products_list}
            ProductService().update_serial_numbers(serials)
            ProductService().delete_list(list_id_products)

        RequestService().mark_completed(self.item.id, movement_id, login)
        yield rx.toast.success("Заявку виконано, рух сформовано!")
        yield rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + str(self.item.id), replace=True)

    def _group_products(self, products_list) -> List[MovementProductsCatalog]:
        catalog_ids: List[int] = []
        for product in products_list:
            if product.id_product_catalog not in catalog_ids:
                catalog_ids.append(product.id_product_catalog)
        result: List[MovementProductsCatalog] = []
        for catalog_id in catalog_ids:
            mpc = MovementProductsCatalog(id_product_catalog=catalog_id, count=0, products=[])
            for product in products_list:
                if product.id_product_catalog == catalog_id:
                    mpc.products.append(product)
                    mpc.count += 1
            result.append(mpc)
        return result
