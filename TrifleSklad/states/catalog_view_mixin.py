from typing import ClassVar, Dict, List, Tuple

import reflex as rx

from TrifleSklad.declared import StorageType, movements_type_list
from TrifleSklad.services._catalog_helpers import toggle_sort_specs

_ALL_STORAGE_TYPES: Tuple[int, ...] = (
    StorageType.WAREHOUSE,
    StorageType.TECHNICAL_SITE,
    StorageType.DEPARTMENT,
    StorageType.CLIENT,
)


class CatalogViewMixin(rx.State, mixin=True):
    """Спільний міксин фільтрів (типи місць зберігання / типи рухів) та
    мульти-сортування для 360°-карток розділу «Каталог»."""

    DEFAULT_TABLE_SORTS: ClassVar[Dict[str, List[Tuple[str, str]]]] = {}
    ALLOWED_MOVEMENT_TYPES: ClassVar[Tuple[int, ...]] = tuple(movements_type_list.keys())

    table_sorts: Dict[str, List[Tuple[str, str]]] = {}
    selected_storage_types: List[int] = [StorageType.WAREHOUSE]
    selected_movement_types: List[int] = []

    def _reset_view_filters_and_sorts(self) -> None:
        self.table_sorts = {k: list(v) for k, v in self.DEFAULT_TABLE_SORTS.items()}
        self.selected_storage_types = [StorageType.WAREHOUSE]
        self.selected_movement_types = []

    def _get_table_sort(self, table_key: str) -> List[Tuple[str, str]]:
        return list(
            self.table_sorts.get(table_key, self.DEFAULT_TABLE_SORTS.get(table_key, []))
        )

    def _on_table_sort_changed(self, table_key: str) -> None:
        """Хук перезавантаження таблиці після зміни сортування."""

    def _on_storage_types_changed(self) -> None:
        """Хук перезавантаження вкладок після зміни типів місць зберігання."""

    def _on_movement_types_changed(self) -> None:
        """Хук перезавантаження таблиці рухів після зміни фільтра типу руху."""

    @rx.var
    def multi_sort_directions(self) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for tbl in set(self.DEFAULT_TABLE_SORTS.keys()) | set(self.table_sorts.keys()):
            specs = self.table_sorts.get(tbl, self.DEFAULT_TABLE_SORTS.get(tbl, []))
            for col_key, direction in specs:
                result[f"{tbl}:{col_key}"] = direction
        return result

    @rx.var
    def multi_sort_indices(self) -> Dict[str, int]:
        result: Dict[str, int] = {}
        for tbl in set(self.DEFAULT_TABLE_SORTS.keys()) | set(self.table_sorts.keys()):
            specs = self.table_sorts.get(tbl, self.DEFAULT_TABLE_SORTS.get(tbl, []))
            for idx, (col_key, _) in enumerate(specs):
                result[f"{tbl}:{col_key}"] = idx + 1
        return result

    @rx.var
    def multi_sort_has_multiple(self) -> Dict[str, bool]:
        result: Dict[str, bool] = {}
        for tbl in set(self.DEFAULT_TABLE_SORTS.keys()) | set(self.table_sorts.keys()):
            specs = self.table_sorts.get(tbl, self.DEFAULT_TABLE_SORTS.get(tbl, []))
            result[tbl] = len(specs) > 1
        return result

    @rx.var
    def include_warehouse_type(self) -> bool:
        return StorageType.WAREHOUSE in self.selected_storage_types

    @rx.var
    def include_site_type(self) -> bool:
        return StorageType.TECHNICAL_SITE in self.selected_storage_types

    @rx.var
    def include_department_type(self) -> bool:
        return StorageType.DEPARTMENT in self.selected_storage_types

    @rx.var
    def include_client_type(self) -> bool:
        return StorageType.CLIENT in self.selected_storage_types

    @rx.var
    def all_storage_types_selected(self) -> bool:
        return len(set(self.selected_storage_types)) == len(_ALL_STORAGE_TYPES)

    @rx.var
    def is_default_storage_types(self) -> bool:
        return set(self.selected_storage_types) == {StorageType.WAREHOUSE}

    @rx.var
    def view_movement_types_for_filter(self) -> List[Tuple[int, str, bool]]:
        return [
            (m_type, movements_type_list.get(m_type, "—"), m_type in self.selected_movement_types)
            for m_type in self.ALLOWED_MOVEMENT_TYPES
            if m_type in movements_type_list
        ]

    @rx.var
    def has_movement_type_filter(self) -> bool:
        return len(self.selected_movement_types) > 0

    @rx.event
    def toggle_table_sort(self, table_key: str, column: str):
        default = self.DEFAULT_TABLE_SORTS.get(table_key, [])
        current = self.table_sorts.get(table_key, default)
        new_specs = toggle_sort_specs(current, column, default)
        updated = dict(self.table_sorts)
        updated[table_key] = new_specs
        self.table_sorts = updated
        self._on_table_sort_changed(table_key)

    @rx.event
    def set_storage_type_filter(self, st_type: int, checked: bool):
        current = [t for t in self.selected_storage_types if t != st_type]
        if checked:
            current.append(st_type)
        self.selected_storage_types = current
        self._on_storage_types_changed()

    @rx.event
    def select_all_storage_types(self):
        self.selected_storage_types = list(_ALL_STORAGE_TYPES)
        self._on_storage_types_changed()

    @rx.event
    def reset_storage_types_warehouse_only(self):
        self.selected_storage_types = [StorageType.WAREHOUSE]
        self._on_storage_types_changed()

    @rx.event
    def set_view_movement_type(self, m_type: int, checked: bool):
        current = [t for t in self.selected_movement_types if t != m_type]
        if checked:
            current.append(m_type)
        self.selected_movement_types = current
        self._on_movement_types_changed()

    @rx.event
    def reset_view_movement_types(self):
        if not self.selected_movement_types:
            return
        self.selected_movement_types = []
        self._on_movement_types_changed()
