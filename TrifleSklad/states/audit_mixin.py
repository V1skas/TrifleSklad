from typing import ClassVar, Dict, List, Optional

import reflex as rx

from TrifleSklad.actions import Action as SystemAction
from TrifleSklad.services.audit import AuditService, HistoryRow


class AuditHistoryMixin(rx.State, mixin=True):
    """Блок «Історія змін» для сторінок перегляду. Підмішується в кожен
    `View*State` (поруч з `AppState`): `class ViewXState(AuditHistoryMixin, AppState)`.
    Конкретний стан задає class-var `HISTORY_TABLE`/`HISTORY_ACTION`/
    `HISTORY_DETAIL_ACTION` і викликає `self._load_history(record_id)` у кінці
    свого `on_load` — за зразком `ViewUnitsReportState._load_unit`."""

    HISTORY_TABLE: ClassVar[str] = ""
    HISTORY_ACTION: ClassVar[Optional[SystemAction]] = None
    HISTORY_DETAIL_ACTION: ClassVar[Optional[SystemAction]] = None
    HISTORY_PAGE_SIZE: ClassVar[int] = 5

    history_entries: List[HistoryRow] = []
    history_expanded: Dict[int, bool] = {}
    history_has_more: bool = False
    _history_record_id: str = ""
    _history_next_offset: int = 0

    @rx.event
    def toggle_history(self, log_id: int):
        self.history_expanded[log_id] = not self.history_expanded.get(log_id, False)

    @rx.var
    def has_history(self) -> bool:
        return len(self.history_entries) > 0

    @rx.var
    def can_view_history(self) -> bool:
        return self.HISTORY_ACTION is not None and self.has_permission(self.HISTORY_ACTION)

    @rx.var
    def can_view_history_detail(self) -> bool:
        return self.HISTORY_DETAIL_ACTION is not None and self.has_permission(self.HISTORY_DETAIL_ACTION)

    def _sanitize_history_entries(self, entries: List[HistoryRow]) -> List[HistoryRow]:
        if self.can_view_history_detail:
            return entries
        return [
            (log_id, date, actor, action, summary, [], reason)
            for log_id, date, actor, action, summary, _, reason in entries
        ]

    def _load_history(self, record_id) -> None:
        self.history_expanded = {}
        self._history_record_id = str(record_id)
        self._history_next_offset = 0
        if not self.can_view_history:
            self.history_entries = []
            self.history_has_more = False
            return
        entries, next_offset, has_more = AuditService().history_page(
            self.HISTORY_TABLE,
            self._history_record_id,
            limit=self.HISTORY_PAGE_SIZE,
            offset=0,
        )
        self.history_entries = self._sanitize_history_entries(entries)
        self._history_next_offset = next_offset
        self.history_has_more = has_more

    @rx.event
    def load_more_history(self):
        if not self.can_view_history or not self.history_has_more or not self._history_record_id:
            return
        entries, next_offset, has_more = AuditService().history_page(
            self.HISTORY_TABLE,
            self._history_record_id,
            limit=self.HISTORY_PAGE_SIZE,
            offset=self._history_next_offset,
        )
        self.history_entries = self.history_entries + self._sanitize_history_entries(entries)
        self._history_next_offset = next_offset
        self.history_has_more = has_more
