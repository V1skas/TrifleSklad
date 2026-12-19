from typing import ClassVar, Dict, List, Tuple

import reflex as rx

from TrifleSklad.declared import movements_status_list
from TrifleSklad.services.lookup_service import (
    DEFAULT_LOOKUP_LIMIT,
    LookupOption,
    LookupService,
)
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.utils.clock import now_local

# Сентинел «без фільтра» для select-ів (Radix забороняє порожнє value у item).
ALL = "all"

# Скидання прокрутки тіла сторінки на початок після зміни сторінки/фільтра:
# короткий список інакше лишається за межами видимої області (scrollTop від
# попередньої, довшої сторінки). id проставлено на скролері в page_wrapper.
# Публічна константа — переиспользується і звітами з пагінацією
# (states/units_report.py, states/catalog_movements_report.py), щоб id скролера
# лишався єдиним джерелом істини й не розсинхронився при зміні.
SCROLL_TOP_SCRIPT = (
    "const el=document.getElementById('page-scroll-body');"
    "if(el){requestAnimationFrame(()=>{el.scrollTop=0;});}"
)


class MovementListFilterMixin(rx.State, mixin=True):
    """Спільна логіка списків руху ТМЦ: сторінкування + фільтр за датою/статусами
    + (контекстно) за складом/власником відправлення/призначення.
    Підмішується в кожен `List*State`; конкретний запит до БД виконує `_reload`,
    який реалізує клас-нащадок (різні DAO/типи)."""

    # Пагінація
    _current_page: int = 1
    _all_pages: int = 1
    _limit: int = 20

    # Сортування
    DEFAULT_SORT_SPECS: ClassVar[List[Tuple[str, str]]] = [("date", "desc")]
    sort_specs: List[Tuple[str, str]] = [("date", "desc")]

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
        return self.sort_specs[0][0] if self.sort_specs else "date"

    @rx.var
    def sort_dir(self) -> str:
        return self.sort_specs[0][1] if self.sort_specs else "desc"

    # Чи скидались значення фільтрів у цій сесії. Скид робиться лише при першому
    # вході в розділ; повернення з детального перегляду (повторний монтаж
    # сторінки) зберігає фільтр — тільки перечитує опції й перезавантажує список.
    _filters_initialized: bool = False

    # Фільтр (карта з'являється по кнопці)
    is_filter_open: bool = False
    # Фільтр за датою вмикається перемикачем і застосовується по «Застосувати».
    filter_date_enabled: bool = False
    filter_date_from: str = ""
    filter_date_to: str = ""
    selected_statuses: List[int] = []

    # Фільтр за місцем/власником (застосовується кнопкою «Застосувати», як дата).
    # Який саме з них показувати — вирішує конкретна секція (передає у filter_card).
    filter_incoming_storage: str = ALL
    filter_destination_storage: str = ALL
    filter_incoming_owner: str = ALL
    filter_destination_owner: str = ALL

    # Фільтр за позиціями каталогу, що входять до руху (мультивибір із серверною
    # порційною видачею + пошуком). Спільний для всіх типів руху.
    selected_catalog_ids: List[int] = []
    catalog_filter_open: bool = False
    catalog_filter_search: str = ""
    # Звуження списку в поповері за категорією (лише навігація, не впливає на
    # результат списку руху). ALL — усі категорії.
    catalog_filter_category: str = ALL
    catalog_filter_pinned: List[LookupOption] = []
    catalog_filter_items: List[LookupOption] = []
    catalog_filter_offset: int = 0
    catalog_filter_has_more: bool = False
    catalog_filter_loading: bool = False

    # Опції селектів фільтра (власники та категорії — малі довідники;
    # великі склади/клієнти/постачальники/працівники переведені на LookupMixin).
    list_owners: List[Tuple[str, str]] = []
    # Категорії для звуження поповера: (назва, id-рядок).
    list_categories: List[Tuple[str, str]] = []

    # Має реалізувати нащадок: оновлює self.items і self._all_pages за поточними
    # сторінкою/фільтрами (виклик відповідного DAO.get_paginated/...).
    def _reload(self) -> None:
        raise NotImplementedError

    # Vars
    # ======================
    @rx.var
    def get_current_page(self) -> str:
        return str(self._current_page)

    @rx.var
    def get_all_pages(self) -> str:
        return str(self._all_pages)

    @rx.var
    def has_active_filters(self) -> bool:
        return bool(
            self.filter_date_enabled
            or self.selected_statuses
            or self.selected_catalog_ids
            or self.filter_incoming_storage != ALL
            or self.filter_destination_storage != ALL
            or self.filter_incoming_owner != ALL
            or self.filter_destination_owner != ALL
        )

    @rx.var
    def statuses_for_filter(self) -> List[Tuple[int, str, bool]]:
        # (індекс статусу, назва, чи обраний)
        return [
            (index, name, index in self.selected_statuses)
            for index, name in enumerate(movements_status_list)
        ]

    @rx.var
    def catalog_filter_count(self) -> int:
        return len(self.selected_catalog_ids)

    @rx.var
    def catalog_filter_empty(self) -> bool:
        return (
            not self.catalog_filter_loading
            and len(self.catalog_filter_pinned) == 0
            and len(self.catalog_filter_items) == 0
        )

    def _reload_catalog_filter_pinned(self) -> None:
        if not self.selected_catalog_ids:
            self.catalog_filter_pinned = []
            return
        with rx.session() as session:
            self.catalog_filter_pinned = LookupService.resolve_labels(
                session, "product_catalog", self.selected_catalog_ids
            )

    def _reload_catalog_filter_page(self, reset: bool) -> None:
        if reset:
            self.catalog_filter_offset = 0
            self.catalog_filter_items = []
        cat_filter = (
            self.catalog_filter_category
            if self.catalog_filter_category != ALL
            else None
        )
        filters = {
            "category_id": cat_filter,
            "exclude_ids": list(self.selected_catalog_ids),
        }
        self.catalog_filter_loading = True
        with rx.session() as session:
            page = LookupService.search_page(
                session,
                "product_catalog",
                query=self.catalog_filter_search,
                offset=self.catalog_filter_offset,
                limit=DEFAULT_LOOKUP_LIMIT,
                filters=filters,
            )
        if reset:
            self.catalog_filter_items = page.items
        else:
            existing = {opt.id for opt in self.catalog_filter_items}
            self.catalog_filter_items = list(self.catalog_filter_items) + [
                opt for opt in page.items if opt.id not in existing
            ]
        self.catalog_filter_offset += len(page.items)
        self.catalog_filter_has_more = page.has_more
        self.catalog_filter_loading = False
    # ======================

    # Backend only
    # ======================
    def _date_from_eff(self) -> str:
        # Дата застосовується лише коли перемикач увімкнено.
        return self.filter_date_from if self.filter_date_enabled else ""

    def _date_to_eff(self) -> str:
        return self.filter_date_to if self.filter_date_enabled else ""

    def _load_filter_options(self) -> None:
        self.list_owners = [(o.title, str(o.id)) for o in OwnerService().get_list_items()]
        self.list_categories = [
            (label, cid) for cid, label in ProductCategoryService().get_hierarchy_options()
        ]

    def _load_section_filter_options(self) -> None:
        """Опції секційних фільтрів (переозначає підклас)."""

    def _reset_section_filter_values(self) -> None:
        """Скидання значень секційних фільтрів до дефолтів (переозначає підклас)."""

    def _reset_filter_values(self) -> None:
        """Скидання ЗНАЧЕНЬ базових фільтрів до дефолтів. Не чіпає is_filter_open
        (кнопка «Скинути» лишає картку відкритою) — це робить _enter_list."""
        today = now_local().date().isoformat()
        self._current_page = 1
        self.filter_date_enabled = False
        # Дати за замовчуванням — сьогодні (видимі й у state), щоб фільтр спрацював
        # одразу після увімкнення перемикача, навіть якщо дату не чіпали.
        self.filter_date_from = today
        self.filter_date_to = today
        self.selected_statuses = []
        self.selected_catalog_ids = []
        self.catalog_filter_open = False
        self.catalog_filter_search = ""
        self.catalog_filter_category = ALL
        self.catalog_filter_pinned = []
        self.catalog_filter_items = []
        self.catalog_filter_offset = 0
        self.catalog_filter_has_more = False
        self.catalog_filter_loading = False
        self.filter_incoming_storage = ALL
        self.filter_destination_storage = ALL
        self.filter_incoming_owner = ALL
        self.filter_destination_owner = ALL

    def _enter_list(self) -> None:
        """Викликати в on_load кожного списку. Опції довідників перечитуються
        завжди (щоб підхопити нові записи), а значення фільтрів скидаються лише
        при ПЕРШОМУ вході в розділ у межах сесії — повернення з детального
        перегляду (повторний монтаж) зберігає фільтр."""
        new_limit = SettingsService.get_int("default_page_size")
        if self._limit != new_limit:
            self._limit = new_limit
            self._current_page = 1
        self._load_filter_options()
        self._load_section_filter_options()
        if not self._filters_initialized:
            self._filters_initialized = True
            self.is_filter_open = False
            self.sort_specs = list(self.DEFAULT_SORT_SPECS)
            self._reset_filter_values()
            self._reset_section_filter_values()
    # ======================

    # Event handlers
    # ======================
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
        self._current_page = 1
        self._reload()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def toggle_filter(self):
        self.is_filter_open = not self.is_filter_open

    def _apply_filters(self):
        """Застосувати фільтри одразу (окремої кнопки «Застосувати» немає):
        на 1-у сторінку, перезавантажити список, прокрутка вгору."""
        self._current_page = 1
        self._reload()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def on_change_filter_date_enabled(self, value: bool):
        self.filter_date_enabled = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_date_from(self, value: str):
        self.filter_date_from = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_date_to(self, value: str):
        self.filter_date_to = value
        return self._apply_filters()

    @rx.event
    def set_status(self, index: int, checked: bool):
        if checked and index not in self.selected_statuses:
            self.selected_statuses = self.selected_statuses + [index]
        elif not checked and index in self.selected_statuses:
            self.selected_statuses = [s for s in self.selected_statuses if s != index]
        return self._apply_filters()

    @rx.event
    def set_catalog_filter_open(self, is_open: bool):
        self.catalog_filter_open = is_open
        if is_open:
            self.catalog_filter_search = ""
            self._reload_catalog_filter_pinned()
            self._reload_catalog_filter_page(reset=True)
        else:
            self.catalog_filter_search = ""

    @rx.event
    def set_catalog_search(self, value: str):
        # Звужує лише перелік у поповері; список руху не перезавантажує.
        self.catalog_filter_search = value
        self._reload_catalog_filter_page(reset=True)

    @rx.event
    def set_catalog_category(self, value: str):
        # Звужує лише перелік у поповері; список руху не перезавантажує.
        self.catalog_filter_category = value
        self._reload_catalog_filter_page(reset=True)

    @rx.event
    def load_more_catalog_filter(self):
        if self.catalog_filter_loading or not self.catalog_filter_has_more:
            return
        self._reload_catalog_filter_page(reset=False)

    @rx.event
    def toggle_catalog(self, id_str: str):
        # Клік по позиції каталогу — додати/зняти галочку; обрана позиція одразу
        # спливає наверх і список руху одразу перезавантажується.
        cid = int(id_str)
        if cid in self.selected_catalog_ids:
            self.selected_catalog_ids = [x for x in self.selected_catalog_ids if x != cid]
        else:
            self.selected_catalog_ids = self.selected_catalog_ids + [cid]
        if self.catalog_filter_open:
            self._reload_catalog_filter_pinned()
            self._reload_catalog_filter_page(reset=True)
        return self._apply_filters()

    @rx.event
    def on_change_filter_incoming_storage(self, value: str):
        self.filter_incoming_storage = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_destination_storage(self, value: str):
        self.filter_destination_storage = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_incoming_owner(self, value: str):
        self.filter_incoming_owner = value
        return self._apply_filters()

    @rx.event
    def on_change_filter_destination_owner(self, value: str):
        self.filter_destination_owner = value
        return self._apply_filters()

    @rx.event
    def reset_filters(self):
        # Значення секційних фільтрів скидає хук (переозначений у підкласах);
        # is_filter_open не чіпаємо — картка лишається відкритою.
        self.sort_specs = list(self.DEFAULT_SORT_SPECS)
        self._reset_filter_values()
        self._reset_section_filter_values()
        self._reload()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def current_page_increment(self):
        if self._current_page + 1 <= self._all_pages:
            self._current_page += 1
            self._reload()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def current_page_decrement(self):
        if self._current_page > 1:
            self._current_page -= 1
            self._reload()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def on_change_current_page(self, value: str):
        if value != "" and value.isdigit() and 0 < int(value) <= self._all_pages:
            self._current_page = int(value)
            self._reload()
            return rx.call_script(SCROLL_TOP_SCRIPT)
    # ======================
