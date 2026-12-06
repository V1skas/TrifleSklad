from typing import List

import reflex as rx

from TrifleSklad.actions import Action
from TrifleSklad.services.catalog_dto import (
    AttentionProductRow,
    CatalogSearchGroup,
)
from TrifleSklad.services.catalog_hub import CatalogHubService
from TrifleSklad.states.app import AppState

_CATALOG_HUB_ACTIONS = (
    Action.PRODUCTS_LIST,
    Action.CATEGORIES_LIST,
    Action.OWNERS_LIST,
    Action.STORAGE_LIST,
    Action.CLIENT_LIST,
    Action.SUPPLIERS_LIST,
    Action.PAYMENT_TYPE_LIST,
    Action.NDS_RATES_LIST,
)


class CatalogHubState(AppState):
    """Стан живого хаба /catalog: наскрізний пошук та блок уваги."""

    in_progress: bool = True
    search_query: str = ""
    search_groups: List[CatalogSearchGroup] = []
    zero_stock_items: List[AttentionProductRow] = []
    zero_stock_total: int = 0

    @rx.var
    def has_search_query(self) -> bool:
        return len(self.search_query.strip()) >= 2

    @rx.var
    def has_search_results(self) -> bool:
        return len(self.search_groups) > 0

    @rx.var
    def can_see_attention(self) -> bool:
        return Action.PRODUCTS_LIST in self.user_actions

    @rx.var
    def has_attention_items(self) -> bool:
        return self.zero_stock_total > 0

    @rx.var
    def has_zero_stock(self) -> bool:
        return self.zero_stock_total > 0

    @rx.event
    async def on_load(self):
        guard = self.access_guard_any(*_CATALOG_HUB_ACTIONS)
        if guard is not None:
            yield guard
            return
        from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

        sidebar = await self.get_state(CatalogSidebarState)
        sidebar.catalog_tree_open = False
        try:
            self.in_progress = True
            allowed = set(self.user_actions)
            svc = CatalogHubService()
            zero_items, zero_total = svc.get_attention_summary(allowed, limit=8)
            self.zero_stock_items = zero_items
            self.zero_stock_total = zero_total
            if len(self.search_query.strip()) >= 2:
                self.search_groups = svc.global_search(self.search_query, allowed, limit=5)
            else:
                self.search_groups = []
            self.in_progress = False
        except Exception:
            self.in_progress = False
            yield rx.toast.error("Під час завантаження огляду каталогу сталася помилка.")

    @rx.event
    def set_search_query(self, value: str):
        self.search_query = value
        if len(value.strip()) < 2:
            self.search_groups = []
            return
        try:
            self.search_groups = CatalogHubService().global_search(
                value, set(self.user_actions), limit=5
            )
        except Exception:
            yield rx.toast.error("Помилка під час наскрізного пошуку.")

    @rx.event
    def clear_search(self):
        self.search_query = ""
        self.search_groups = []
