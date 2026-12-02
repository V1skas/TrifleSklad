import time
from typing import ClassVar, Dict, List, Optional, Tuple

import reflex as rx

from TrifleSklad.movement.list_mixin import SCROLL_TOP_SCRIPT
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.states.audit_mixin import AuditHistoryMixin


MEASURE_CATALOG_TABLE_SCRIPT = (
    "new Promise((resolve) => {"
    "  requestAnimationFrame(() => requestAnimationFrame(() => {"
    "    const box = document.getElementById('catalog-table-viewport');"
    "    if (!box) { resolve(0); return; }"
    "    const avail = box.clientHeight;"
    "    if (!avail || avail < 80) { resolve(0); return; }"
    "    const thead = box.querySelector('thead');"
    "    const row = box.querySelector('tbody tr');"
    "    const headH = thead ? thead.getBoundingClientRect().height : 40;"
    "    const rowH = row ? Math.max(row.getBoundingClientRect().height, 42) : 44;"
    "    const fit = Math.floor((avail - headH - 2) / rowH);"
    "    resolve(Math.max(4, Math.min(100, fit)));"
    "  }));"
    "})"
)


def measure_catalog_table_event(callback):
    """Запускає замір доступної висоти #catalog-table-viewport і передає число рядків."""
    return rx.call_script(MEASURE_CATALOG_TABLE_SCRIPT, callback=callback)


def resize_catalog_table_event(callback):
    """Debounce-обробник ресайзу вікна для перерахунку динамічної пагінації."""
    return rx.call_script(MEASURE_CATALOG_TABLE_SCRIPT, callback=callback).debounce(180)


class CatalogInspectorMixin(AuditHistoryMixin, rx.State, mixin=True):
    """Спільний міксин списків каталогу:
    - серверна мульти-сортировка та пагінація;
    - Split Inspector Drawer із лінивим завантаженням вкладок;
    - збереження контексту при переході в 360°-картку/редагування та поверненні назад;
    - діалог безпечного видалення (`safe_delete_dialog`).
    """

    DEFAULT_SORT_SPECS: ClassVar[List[Tuple[str, str]]] = [("title", "asc")]
    DEFAULT_DRAWER_TAB: ClassVar[str] = "summary"
    DRAWER_UNITS_LIMIT: ClassVar[int] = 50

    sort_specs: List[Tuple[str, str]] = [("title", "asc")]
    _current_page: int = 1
    _all_pages: int = 1
    _limit_items: int = 20
    _viewport_limit: int = 0
    total_count: int = 0

    selected_id: int = 0
    is_drawer_open: bool = False
    active_drawer_tab: str = "summary"
    drawer_loading: bool = False
    _loaded_drawer_tabs: List[str] = []
    _keep_drawer_on_return: bool = False
    _return_restored_at: float = 0.0
    _initialized: bool = False

    # Стан діалогу безпечного видалення
    delete_dialog_open: bool = False
    delete_target_id: int = 0
    delete_target_title: str = ""
    delete_allowed: bool = False
    delete_blocked_reason: str = ""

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
    def get_current_page(self) -> str:
        return str(self._current_page)

    @rx.var
    def get_all_pages(self) -> str:
        return str(self._all_pages)

    def _reload_list(self) -> None:
        raise NotImplementedError

    def _load_drawer_tab(self, tab: str) -> None:
        raise NotImplementedError

    def _reset_drawer_payload(self) -> None:
        """Очищає закешовані дані Drawer при виборі іншого рядка або закритті."""

    def _check_can_delete(self, item_id: int) -> Tuple[bool, str]:
        raise NotImplementedError

    def _execute_delete(self, item_id: int) -> bool:
        raise NotImplementedError

    async def _after_delete_refresh(self) -> None:
        """Додаткове оновлення (наприклад, лічильників бокової панелі)."""
        return None

    def _consume_return_flag(self) -> bool:
        """Перевіряє, чи відбулося повернення назад з 360°/форми.
        Вікно в 0.8 с захищає від подвійного виклику on_load + on_mount у Reflex."""
        now = time.monotonic()
        if self._keep_drawer_on_return:
            self._keep_drawer_on_return = False
            self._return_restored_at = now
            return True
        if self._return_restored_at > 0 and (now - self._return_restored_at) < 0.8:
            return True
        return False

    def _ensure_drawer_tab_loaded(self, tab: str) -> None:
        if self.selected_id <= 0:
            return
        if tab in self._loaded_drawer_tabs:
            return
        self.drawer_loading = True
        self._load_drawer_tab(tab)
        if tab not in self._loaded_drawer_tabs:
            self._loaded_drawer_tabs = self._loaded_drawer_tabs + [tab]
        self.drawer_loading = False

    def _open_drawer_for(self, item_id: int, default_tab: Optional[str] = None) -> None:
        target_tab = default_tab or self.DEFAULT_DRAWER_TAB
        if self.selected_id != item_id:
            self.selected_id = item_id
            self._loaded_drawer_tabs = []
            self._reset_drawer_payload()
        self.active_drawer_tab = target_tab
        self.is_drawer_open = True
        self._ensure_drawer_tab_loaded(target_tab)

    @rx.event
    def close_drawer(self):
        self.is_drawer_open = False

    @rx.event
    def set_drawer_tab(self, tab: str):
        if not tab:
            return
        self.active_drawer_tab = tab
        self._ensure_drawer_tab_loaded(tab)

    def _resolve_initial_limit(self, fallback: int) -> int:
        return self._viewport_limit if self._viewport_limit > 0 else fallback

    @rx.event
    def apply_viewport_page_size(self, rows: int):
        if not isinstance(rows, int) or rows <= 0:
            return
        clamped = max(4, min(100, rows))
        self._viewport_limit = clamped
        if clamped == self._limit_items:
            return
        first_idx = max(0, (self._current_page - 1) * self._limit_items)
        self._limit_items = clamped
        self._current_page = (first_idx // clamped) + 1
        self._reload_list()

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
        self._reload_list()
        return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def current_page_increment(self):
        if self._current_page + 1 <= self._all_pages:
            self._current_page += 1
            self._reload_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def current_page_decrement(self):
        if self._current_page > 1:
            self._current_page -= 1
            self._reload_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def on_change_current_page(self, value: str):
        if value != "" and value.isdigit() and 0 < int(value) <= self._all_pages:
            self._current_page = int(value)
            self._reload_list()
            return rx.call_script(SCROLL_TOP_SCRIPT)

    @rx.event
    def set_delete_dialog_open(self, value: bool):
        self.delete_dialog_open = value

    def _prepare_delete_dialog(self, item_id: int, title: str) -> None:
        allowed, reason = self._check_can_delete(item_id)
        self.delete_target_id = item_id
        self.delete_target_title = title
        self.delete_allowed = allowed
        self.delete_blocked_reason = reason
        self.delete_dialog_open = True

    @rx.event
    async def confirm_delete(self):
        if self.delete_target_id <= 0:
            return
        try:
            ok = self._execute_delete(self.delete_target_id)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час видалення сталася помилка. Спробуйте ще раз.")
            return

        if not ok:
            yield rx.toast.error("Запис не знайдено.")
            self.delete_dialog_open = False
            return

        if self.selected_id == self.delete_target_id:
            self.is_drawer_open = False
            self.selected_id = 0
            self._loaded_drawer_tabs = []
            self._reset_drawer_payload()

        self.delete_dialog_open = False
        self._reload_list()
        await self._after_delete_refresh()
        yield rx.toast.success("Запис успішно видалено!")
