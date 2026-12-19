from typing import ClassVar, List, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.declared import MovementsStatus, movements_status_list, movements_type_list
from TrifleSklad.models import Movement
from TrifleSklad.services.movement import MovementService


class CancelWithReasonMixin(rx.State, mixin=True):
    """Спільний діалог причини скасування руху (TS-56): необов'язкова причина
    коригування, введена перед підтвердженням скасування — йде в аудит поруч
    із самою дією (зміна статусу на «Скасовано», або для постачання —
    видалення запису)."""

    CANCEL_EVENT_NAME: ClassVar[str] = "on_click_cancel"

    cancel_reason: str = ""
    is_cancel_reason_dialog_open: bool = False

    cancel_conflict_movements: List[Movement] = []
    is_cancel_conflict_dialog_open: bool = False
    _conflict_dialog_return_ids: List[int] = []

    @rx.var
    def cancel_conflict_rows(self) -> List[Tuple[str, str, str, str, str]]:
        return [
            (
                str(m.id),
                movements_type_list.get(m.type, "—"),
                m.date,
                movements_status_list[m.status],
                routes.movement_view_url(m.type, m.id),
            )
            for m in self.cancel_conflict_movements
        ]

    @rx.event
    def set_cancel_conflict_dialog_open(self, value: bool):
        self.is_cancel_conflict_dialog_open = value
        if not value and getattr(self, "item", None) is not None and self.item.id is not None:
            self._conflict_dialog_return_ids = [
                mid for mid in self._conflict_dialog_return_ids if mid != self.item.id
            ]

    @rx.event
    def open_conflict_movement(self, url: str):
        item = getattr(self, "item", None)
        if item is not None and item.id is not None:
            if item.id not in self._conflict_dialog_return_ids:
                self._conflict_dialog_return_ids = self._conflict_dialog_return_ids + [item.id]
        self.is_cancel_conflict_dialog_open = False
        return rx.redirect(url)

    def _restore_or_reset_conflict_dialog(
        self, movement_id: int, product_ids: List[int], is_canceled: bool = False
    ) -> None:
        """Викликається в on_load кожного View*State після завантаження запису."""
        if movement_id in self._conflict_dialog_return_ids:
            self._conflict_dialog_return_ids = [
                mid for mid in self._conflict_dialog_return_ids if mid != movement_id
            ]
            if not is_canceled and product_ids:
                related = MovementService().get_with_products_from_id(product_ids, movement_id)
                if related:
                    self.cancel_conflict_movements = related
                    self.is_cancel_conflict_dialog_open = True
                    return
        self.cancel_conflict_movements = []
        self.is_cancel_conflict_dialog_open = False

    @rx.event
    def on_change_cancel_reason(self, value: str):
        self.cancel_reason = value

    @rx.event
    def open_cancel_reason_dialog(self):
        self.cancel_reason = ""
        self.is_cancel_reason_dialog_open = True

    @rx.event
    def set_cancel_reason_dialog_open(self, value: bool):
        self.is_cancel_reason_dialog_open = value

    @rx.event
    def confirm_cancel(self):
        self.is_cancel_reason_dialog_open = False
        return getattr(self, self.CANCEL_EVENT_NAME)()
