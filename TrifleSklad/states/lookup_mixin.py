from __future__ import annotations

import inspect
from typing import Any, Dict, List, Optional

import reflex as rx
from pydantic import BaseModel

from TrifleSklad.services.lookup_service import (
    DEFAULT_LOOKUP_LIMIT,
    LookupOption,
    LookupService,
)

LOOKUP_ALL = "all"
_EMPTY_IDS = {"", "-1", "none", "None", LOOKUP_ALL}


class LookupSlot(BaseModel):
    """Стан одного слота асинхронного комбобокса."""

    kind: str = ""
    is_open: bool = False
    search: str = ""
    items: List[LookupOption] = []
    offset: int = 0
    has_more: bool = False
    is_loading: bool = False
    selected_id: str = ""
    selected_label: str = ""
    filters: Dict[str, Any] = {}
    allow_all: bool = False


def _normalize_selected_id(value: Any, *, allow_all: bool) -> str:
    if value is None:
        return LOOKUP_ALL if allow_all else ""
    text = str(value).strip()
    if text in ("", "-1", "None", "none"):
        return LOOKUP_ALL if allow_all else ""
    if text == LOOKUP_ALL:
        return LOOKUP_ALL if allow_all else ""
    return text


def _is_meaningful_id(value: str) -> bool:
    return value not in _EMPTY_IDS


class LookupMixin(rx.State, mixin=True):
    """Спільний міксин для асинхронних комбобоксів із серверним пошуком та прокруткою."""

    lookup_slots: Dict[str, LookupSlot] = {}

    def _put_slot(self, slot: str, updated: LookupSlot) -> None:
        self.lookup_slots = {**self.lookup_slots, slot: updated}

    def _update_slot(self, slot: str, **changes: Any) -> Optional[LookupSlot]:
        current = self.lookup_slots.get(slot)
        if current is None:
            return None
        updated = current.model_copy(update=changes)
        self._put_slot(slot, updated)
        return updated

    def _dispatch_lookup_hook(self, slot: str, item_id: str):
        res = self.on_lookup_selected(slot, item_id)
        if inspect.isgenerator(res):
            return list(res)
        return res

    def on_lookup_selected(self, slot: str, item_id: str) -> Any:
        """Хук для бізнес-логіки конкретної сторінки після вибору або скидання значення."""
        return None

    def lookup_init_slot(
        self,
        slot: str,
        kind: str,
        filters: Optional[Dict[str, Any]] = None,
        selected_id: Any = "",
        selected_label: str = "",
        allow_all: bool = False,
    ) -> None:
        """Реєструє слот у on_load; за потреби резолвить назву за selected_id."""
        norm_id = _normalize_selected_id(selected_id, allow_all=allow_all)
        label = selected_label
        if _is_meaningful_id(norm_id) and not label:
            with rx.session() as session:
                label = LookupService.resolve_label(session, kind, norm_id)
        elif not _is_meaningful_id(norm_id):
            label = ""

        self._put_slot(
            slot,
            LookupSlot(
                kind=kind,
                is_open=False,
                search="",
                items=[],
                offset=0,
                has_more=False,
                is_loading=False,
                selected_id=norm_id,
                selected_label=label,
                filters=dict(filters or {}),
                allow_all=allow_all,
            ),
        )

    def lookup_set_value(
        self,
        slot: str,
        item_id: Any,
        label: Optional[str] = None,
    ) -> None:
        """Програмне встановлення значення (для Edit, reset_filters, заявок та inline-створення)."""
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        norm_id = _normalize_selected_id(item_id, allow_all=current.allow_all)
        resolved_label = ""
        if _is_meaningful_id(norm_id):
            if label is not None:
                resolved_label = label
            else:
                with rx.session() as session:
                    resolved_label = LookupService.resolve_label(session, current.kind, norm_id)
        self._update_slot(
            slot,
            selected_id=norm_id,
            selected_label=resolved_label,
        )

    def lookup_update_filters(
        self,
        slot: str,
        filters: Dict[str, Any],
        reset_selection: bool = False,
    ) -> None:
        """Оновлює динамічні фільтри слота (напр. category_id для product_catalog)."""
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        changes: Dict[str, Any] = {
            "filters": dict(filters),
            "items": [],
            "offset": 0,
            "has_more": False,
            "search": "",
        }
        if reset_selection:
            changes["selected_id"] = LOOKUP_ALL if current.allow_all else ""
            changes["selected_label"] = ""
        updated = self._update_slot(slot, **changes)
        if updated is not None and updated.is_open:
            with rx.session() as session:
                page = LookupService.search_page(
                    session,
                    updated.kind,
                    query="",
                    offset=0,
                    limit=DEFAULT_LOOKUP_LIMIT,
                    filters=updated.filters,
                )
            self._update_slot(
                slot,
                items=page.items,
                offset=len(page.items),
                has_more=page.has_more,
                is_loading=False,
            )

    @rx.event
    def lookup_open_change(self, slot: str, is_open: bool):
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        if not is_open:
            self._update_slot(slot, is_open=False, search="", is_loading=False)
            return
        updated = self._update_slot(
            slot,
            is_open=True,
            search="",
            offset=0,
            items=[],
            has_more=False,
            is_loading=True,
        )
        if updated is None:
            return
        with rx.session() as session:
            page = LookupService.search_page(
                session,
                updated.kind,
                query="",
                offset=0,
                limit=DEFAULT_LOOKUP_LIMIT,
                filters=updated.filters,
            )
        self._update_slot(
            slot,
            items=page.items,
            offset=len(page.items),
            has_more=page.has_more,
            is_loading=False,
        )

    @rx.event
    def lookup_search(self, slot: str, query: str):
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        updated = self._update_slot(
            slot,
            search=query,
            offset=0,
            is_loading=True,
        )
        if updated is None:
            return
        with rx.session() as session:
            page = LookupService.search_page(
                session,
                updated.kind,
                query=query,
                offset=0,
                limit=DEFAULT_LOOKUP_LIMIT,
                filters=updated.filters,
            )
        self._update_slot(
            slot,
            items=page.items,
            offset=len(page.items),
            has_more=page.has_more,
            is_loading=False,
        )

    @rx.event
    def lookup_load_more(self, slot: str):
        current = self.lookup_slots.get(slot)
        if current is None or current.is_loading or not current.has_more:
            return
        self._update_slot(slot, is_loading=True)
        with rx.session() as session:
            page = LookupService.search_page(
                session,
                current.kind,
                query=current.search,
                offset=current.offset,
                limit=DEFAULT_LOOKUP_LIMIT,
                filters=current.filters,
            )
        existing_ids = {opt.id for opt in current.items}
        merged_items = list(current.items) + [
            opt for opt in page.items if opt.id not in existing_ids
        ]
        self._update_slot(
            slot,
            items=merged_items,
            offset=current.offset + len(page.items),
            has_more=page.has_more,
            is_loading=False,
        )

    @rx.event
    def lookup_select(self, slot: str, item_id: str, label: str):
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        self._update_slot(
            slot,
            selected_id=item_id,
            selected_label=label,
            is_open=False,
            search="",
            is_loading=False,
        )
        return self._dispatch_lookup_hook(slot, item_id)

    @rx.event
    def lookup_clear(self, slot: str):
        current = self.lookup_slots.get(slot)
        if current is None:
            return
        new_id = LOOKUP_ALL if current.allow_all else ""
        self._update_slot(
            slot,
            selected_id=new_id,
            selected_label="",
            is_open=False,
            search="",
            is_loading=False,
        )
        return self._dispatch_lookup_hook(slot, new_id)
