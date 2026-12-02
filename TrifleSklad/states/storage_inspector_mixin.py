from typing import List

import reflex as rx

from TrifleSklad.services.catalog_dto import (
    CatalogMovementRow,
    ClientDeviceRow,
    UnitDetailRow,
)
from TrifleSklad.services.storage import StorageService


class StorageInspectorMixin(rx.State, mixin=True):
    """Спільний міксин завантаження ТМЦ, пристроїв та рухів об'єкта/клієнта."""

    insp_positions_count: int = 0
    insp_units_count: int = 0
    insp_excluded_count: int = 0

    insp_units: List[UnitDetailRow] = []
    insp_devices: List[ClientDeviceRow] = []
    insp_units_has_more: bool = False
    insp_units_offset: int = 0
    insp_units_search: str = ""
    insp_movements: List[CatalogMovementRow] = []

    def _reset_storage_inspector(self) -> None:
        self.insp_positions_count = 0
        self.insp_units_count = 0
        self.insp_excluded_count = 0
        self.insp_units = []
        self.insp_devices = []
        self.insp_units_has_more = False
        self.insp_units_offset = 0
        self.insp_units_search = ""
        self.insp_movements = []

    def _load_storage_summary(self, storage_id: int) -> None:
        pos_cnt, u_cnt, excl_cnt = StorageService().get_storage_summary_stats(storage_id)
        self.insp_positions_count = pos_cnt
        self.insp_units_count = u_cnt
        self.insp_excluded_count = excl_cnt

    def _load_storage_units_page(
        self, storage_id: int, *, is_client: bool, reset: bool, limit: int = 50
    ) -> None:
        if storage_id <= 0:
            return
        offset = 0 if reset else self.insp_units_offset
        svc = StorageService()
        if is_client:
            rows, has_more = svc.get_client_devices(
                storage_id, search=self.insp_units_search, limit=limit, offset=offset
            )
            self.insp_devices = rows if reset else (self.insp_devices + rows)
            self.insp_units_offset = len(rows) if reset else (offset + len(rows))
        else:
            rows, has_more = svc.get_storage_units(
                storage_id, search=self.insp_units_search, limit=limit, offset=offset
            )
            self.insp_units = rows if reset else (self.insp_units + rows)
            self.insp_units_offset = len(rows) if reset else (offset + len(rows))
        self.insp_units_has_more = has_more

    def _load_storage_movements_list(
        self, storage_id: int, *, only_client_issues: bool = False, limit: int = 20
    ) -> None:
        self.insp_movements = StorageService().get_storage_movements(
            storage_id, only_client_issues=only_client_issues, limit=limit
        )
