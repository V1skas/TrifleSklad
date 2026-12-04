from typing import List, Set

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.services.catalog_dto import (
    AttentionProductRow,
    CatalogSearchGroup,
    CatalogSectionCard,
)
from TrifleSklad.services.catalog_hub import CatalogHubService
from TrifleSklad.states.app import AppState

_SECTION_META = [
    (
        "products",
        Action.PRODUCTS_LIST,
        "Каталог ТМЦ",
        "Позиції товарів, залишки за об'єктами та пошук за серійними номерами.",
        "package",
        routes.CATALOG_PRODUCTS,
    ),
    (
        "owners",
        Action.OWNERS_LIST,
        "Власники ТМЦ",
        "Баланс ТМЦ та розріз майна за власниками підприємства.",
        "user-round",
        routes.CATALOG_OWNERS,
    ),
    (
        "storages",
        Action.STORAGE_LIST,
        "Об'єкти підприємства",
        "Склади, технічні площадки та відділи з поточними залишками.",
        "warehouse",
        routes.CATALOG_STORAGES,
    ),
    (
        "clients",
        Action.CLIENT_LIST,
        "Клієнти",
        "Клієнтські точки, передане обладнання та договори монтажу.",
        "users",
        routes.CATALOG_CLIENTS,
    ),
    (
        "suppliers",
        Action.SUPPLIERS_LIST,
        "Постачальники",
        "Контрагенти, реквізити, історія та обсяги постачань.",
        "truck",
        routes.CATALOG_SUPPLIERS,
    ),
    (
        "payment_types",
        Action.PAYMENT_TYPE_LIST,
        "Типи оплат",
        "Короткий довідник умов оплати для документів постачання.",
        "credit-card",
        routes.CATALOG_PAYMENT_TYPES,
    ),
    (
        "nds_rates",
        Action.NDS_RATES_LIST,
        "Ставки ПДВ",
        "Ставки податку для розрахунку накладних постачання.",
        "percent",
        routes.CATALOG_NDS_RATES,
    ),
]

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
    """Стан живого хаба /catalog: наскрізний пошук, блок уваги та індекс підрозділів."""

    in_progress: bool = True
    search_query: str = ""
    search_groups: List[CatalogSearchGroup] = []
    zero_stock_items: List[AttentionProductRow] = []
    zero_stock_total: int = 0
    excluded_units_count: int = 0
    section_cards: List[CatalogSectionCard] = []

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
        return self.zero_stock_total > 0 or self.excluded_units_count > 0

    @rx.var
    def has_zero_stock(self) -> bool:
        return self.zero_stock_total > 0

    @rx.var
    def has_excluded_units(self) -> bool:
        return self.excluded_units_count > 0

    def _build_section_cards(self, counts: dict[str, int], allowed: Set[str]) -> List[CatalogSectionCard]:
        cards: List[CatalogSectionCard] = []
        for key, action, title, desc, icon, url in _SECTION_META:
            if action not in allowed:
                continue
            cards.append(
                CatalogSectionCard(
                    key=key,
                    title=title,
                    description=desc,
                    icon=icon,
                    url=url,
                    count=counts.get(key, 0),
                )
            )
        return cards

    @rx.event
    def on_load(self):
        guard = self.access_guard_any(*_CATALOG_HUB_ACTIONS)
        if guard is not None:
            yield guard
            return
        try:
            self.in_progress = True
            allowed = set(self.user_actions)
            svc = CatalogHubService()
            counts = svc.get_overview_counts(allowed)
            self.section_cards = self._build_section_cards(counts, allowed)
            zero_items, zero_total, excl_cnt = svc.get_attention_summary(allowed, limit=8)
            self.zero_stock_items = zero_items
            self.zero_stock_total = zero_total
            self.excluded_units_count = excl_cnt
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
