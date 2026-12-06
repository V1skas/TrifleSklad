from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    CatalogMovementRow,
    ClientDeviceRow,
    UnitDetailRow,
)
from TrifleSklad.services.storage import StorageService


class StorageInspectorMixin(rx.State, mixin=True):
    """Спільний міксин завантаження позицій, одиниць ТМЦ, пристроїв та рухів об'єкта/клієнта."""

    insp_positions_count: int = 0
    insp_units_count: int = 0
    insp_excluded_count: int = 0

    insp_balance_mode: str = "positions"
    insp_positions: List[BalancePositionRow] = []
    insp_positions_has_more: bool = False
    insp_positions_offset: int = 0

    insp_units: List[UnitDetailRow] = []
    insp_devices: List[ClientDeviceRow] = []
    insp_units_has_more: bool = False
    insp_units_offset: int = 0
    insp_units_search: str = ""
    insp_movements: List[CatalogMovementRow] = []
    insp_movements_has_more: bool = False
    insp_movements_offset: int = 0

    @rx.var
    def is_insp_positions_mode(self) -> bool:
        return self.insp_balance_mode == "positions"

    @rx.var
    def insp_balance_has_more(self) -> bool:
        if self.insp_balance_mode == "positions":
            return self.insp_positions_has_more
        return self.insp_units_has_more

    def _reset_storage_inspector(self) -> None:
        self.insp_positions_count = 0
        self.insp_units_count = 0
        self.insp_excluded_count = 0
        self.insp_balance_mode = "positions"
        self.insp_positions = []
        self.insp_positions_has_more = False
        self.insp_positions_offset = 0
        self.insp_units = []
        self.insp_devices = []
        self.insp_units_has_more = False
        self.insp_units_offset = 0
        self.insp_units_search = ""
        self.insp_movements = []
        self.insp_movements_has_more = False
        self.insp_movements_offset = 0

    def _load_storage_summary(self, storage_id: int) -> None:
        pos_cnt, u_cnt, excl_cnt = StorageService().get_storage_summary_stats(storage_id)
        self.insp_positions_count = pos_cnt
        self.insp_units_count = u_cnt
        self.insp_excluded_count = excl_cnt

    def _load_storage_positions_page(
        self,
        storage_id: int,
        *,
        reset: bool,
        limit: int = 50,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> None:
        if storage_id <= 0:
            return
        offset = 0 if reset else self.insp_positions_offset
        rows, has_more = StorageService().get_storage_positions(
            storage_id,
            search=self.insp_units_search,
            sort_specs=sort_specs,
            limit=limit,
            offset=offset,
        )
        self.insp_positions = rows if reset else (self.insp_positions + rows)
        self.insp_positions_offset = len(rows) if reset else (offset + len(rows))
        self.insp_positions_has_more = has_more

    def _load_storage_units_page(
        self,
        storage_id: int,
        *,
        is_client: bool,
        reset: bool,
        limit: int = 50,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> None:
        if storage_id <= 0:
            return
        offset = 0 if reset else self.insp_units_offset
        svc = StorageService()
        if is_client:
            rows, has_more = svc.get_client_devices(
                storage_id,
                search=self.insp_units_search,
                sort_specs=sort_specs,
                limit=limit,
                offset=offset,
            )
            self.insp_devices = rows if reset else (self.insp_devices + rows)
            self.insp_units_offset = len(rows) if reset else (offset + len(rows))
        else:
            rows, has_more = svc.get_storage_units(
                storage_id,
                search=self.insp_units_search,
                sort_specs=sort_specs,
                limit=limit,
                offset=offset,
            )
            self.insp_units = rows if reset else (self.insp_units + rows)
            self.insp_units_offset = len(rows) if reset else (offset + len(rows))
        self.insp_units_has_more = has_more

    def _load_storage_balance(
        self,
        storage_id: int,
        *,
        is_client: bool,
        reset: bool,
        limit: int = 50,
        positions_sort: Optional[Sequence[Tuple[str, str]]] = None,
        units_sort: Optional[Sequence[Tuple[str, str]]] = None,
    ) -> None:
        if self.insp_balance_mode == "positions":
            self._load_storage_positions_page(
                storage_id, reset=reset, limit=limit, sort_specs=positions_sort
            )
        else:
            self._load_storage_units_page(
                storage_id,
                is_client=is_client,
                reset=reset,
                limit=limit,
                sort_specs=units_sort,
            )

    def _load_storage_movements_page(
        self,
        storage_id: int,
        *,
        only_client_issues: bool = False,
        movement_types: Optional[Sequence[int]] = None,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        reset: bool = True,
        limit: int = 50,
    ) -> None:
        if storage_id <= 0:
            return
        offset = 0 if reset else self.insp_movements_offset
        rows, has_more = StorageService().get_storage_movements_page(
            storage_id,
            only_client_issues=only_client_issues,
            movement_types=movement_types,
            sort_specs=sort_specs,
            limit=limit,
            offset=offset,
        )
        self.insp_movements = rows if reset else (self.insp_movements + rows)
        self.insp_movements_offset = len(rows) if reset else (offset + len(rows))
        self.insp_movements_has_more = has_more

    def _load_storage_movements_list(
        self, storage_id: int, *, only_client_issues: bool = False, limit: int = 20
    ) -> None:
        self._load_storage_movements_page(
            storage_id,
            only_client_issues=only_client_issues,
            reset=True,
            limit=limit,
        )
