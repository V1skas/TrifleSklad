import time
from typing import Dict, List, Optional, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.models import ProductCategory
from TrifleSklad.services.catalog_dto import CategoryTreeNode
from TrifleSklad.services.catalog_hub import CatalogHubService
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.audit_mixin import AuditHistoryMixin

NONE = "none"

_CATALOG_LIST_ACTIONS = (
    Action.PRODUCTS_LIST,
    Action.CATEGORIES_LIST,
    Action.OWNERS_LIST,
    Action.STORAGE_LIST,
    Action.CLIENT_LIST,
    Action.SUPPLIERS_LIST,
    Action.PAYMENT_TYPE_LIST,
    Action.NDS_RATES_LIST,
)


class CatalogSidebarState(AuditHistoryMixin, AppState):
    """Стан інтегрованої бічної панелі «Каталог» із деревом категорій та модалкою CRUD."""

    HISTORY_TABLE = "categories"
    HISTORY_ACTION = Action.CATEGORIES_HISTORY
    HISTORY_DETAIL_ACTION = Action.CATEGORIES_HISTORY_DETAIL

    catalog_tree_open: bool = False
    collapsed_cat_ids: List[int] = []
    active_category_id: str = "all"
    category_nodes: List[CategoryTreeNode] = []
    section_counts: Dict[str, int] = {}
    _sidebar_loaded: bool = False
    _sidebar_dirty: bool = True
    _loaded_for_login: str = ""
    _last_loaded_at: float = 0.0

    # Стан модалки категорій
    cat_dialog_open: bool = False
    cat_dialog_mode: str = "add"
    cat_dialog_tab: str = "info"
    cat_id: int = 0
    cat_title: str = ""
    cat_description: str = ""
    cat_parent_id: str = NONE
    cat_parent_options: List[Tuple[str, str]] = []

    # Стан діалогу безпечного видалення категорії
    cat_delete_open: bool = False
    cat_delete_allowed: bool = False
    cat_delete_reason: str = ""

    @rx.var
    def current_path(self) -> str:
        return self.router.url.path or ""

    @rx.var
    def has_catalog_overview_access(self) -> bool:
        return any(a in self.user_actions for a in _CATALOG_LIST_ACTIONS)

    @rx.var
    def can_manage_categories(self) -> bool:
        return any(
            a in self.user_actions
            for a in (
                Action.CATEGORIES_VIEW,
                Action.CATEGORIES_EDIT,
                Action.CATEGORIES_DELETE,
                Action.CATEGORIES_HISTORY,
            )
        )

    @rx.var
    def can_save_category(self) -> bool:
        if self.cat_dialog_mode == "add":
            return Action.CATEGORIES_CREATE in self.user_actions
        return Action.CATEGORIES_EDIT in self.user_actions

    @rx.var
    def visible_category_nodes(self) -> List[CategoryTreeNode]:
        """Фільтрує прихованих нащадків згорнутих вузлів за один прохід."""
        collapsed = set(self.collapsed_cat_ids)
        visible: List[CategoryTreeNode] = []
        skip_until_depth: Optional[int] = None
        for node in self.category_nodes:
            if skip_until_depth is not None:
                if node.depth > skip_until_depth:
                    continue
                skip_until_depth = None
            visible.append(node)
            if node.has_children and node.id in collapsed:
                skip_until_depth = node.depth
        return visible

    @rx.var
    def products_count(self) -> int:
        return self.section_counts.get("products", 0)

    @rx.var
    def owners_count(self) -> int:
        return self.section_counts.get("owners", 0)

    @rx.var
    def storages_count(self) -> int:
        return self.section_counts.get("storages", 0)

    @rx.var
    def clients_count(self) -> int:
        return self.section_counts.get("clients", 0)

    @rx.var
    def suppliers_count(self) -> int:
        return self.section_counts.get("suppliers", 0)

    @rx.var
    def payment_types_count(self) -> int:
        return self.section_counts.get("payment_types", 0)

    @rx.var
    def nds_rates_count(self) -> int:
        return self.section_counts.get("nds_rates", 0)

    def _reload_sidebar_data(self) -> None:
        allowed = set(self.user_actions)
        if Action.PRODUCTS_LIST in allowed or Action.CATEGORIES_LIST in allowed:
            self.category_nodes = ProductCategoryService().get_tree_with_counts()
        else:
            self.category_nodes = []
        self.section_counts = CatalogHubService().get_overview_counts(allowed)
        self._sidebar_loaded = True
        self._sidebar_dirty = False
        self._loaded_for_login = self.user.login if self.user is not None else ""
        self._last_loaded_at = time.monotonic()

    def refresh_sidebar(self) -> None:
        """Примусове оновлення дерева й лічильників після змін у будь-якому підрозділі."""
        if not self._ensure_session():
            return
        self._reload_sidebar_data()

    def mark_dirty(self) -> None:
        self._sidebar_dirty = True

    @rx.event
    def ensure_loaded(self):
        if not self._ensure_session():
            return
        self.catalog_tree_open = False
        current_login = self.user.login if self.user is not None else ""
        now = time.monotonic()
        if (
            self._sidebar_loaded
            and not self._sidebar_dirty
            and self._loaded_for_login == current_login
            and (now - self._last_loaded_at) < 0.8
        ):
            return
        try:
            self._reload_sidebar_data()
        except Exception:
            pass

    @rx.event
    def toggle_catalog_tree(self):
        self.catalog_tree_open = not self.catalog_tree_open

    @rx.event
    def toggle_category_collapse(self, cat_id: int):
        if cat_id in self.collapsed_cat_ids:
            self.collapsed_cat_ids = [cid for cid in self.collapsed_cat_ids if cid != cat_id]
        else:
            self.collapsed_cat_ids = self.collapsed_cat_ids + [cat_id]

    @rx.event
    async def select_category(self, cat_id: str):
        self.active_category_id = cat_id or "all"
        if self.router.url.path == routes.CATALOG_PRODUCTS:
            from TrifleSklad.states.catalog_inspector_mixin import measure_catalog_table_event
            from TrifleSklad.states.product import ListProductsState

            products_state = await self.get_state(ListProductsState)
            products_state.apply_category_from_sidebar(self.active_category_id)
            return measure_catalog_table_event(ListProductsState.apply_viewport_page_size)
        if self.active_category_id == "all":
            return rx.redirect(routes.CATALOG_PRODUCTS)
        return rx.redirect(f"{routes.CATALOG_PRODUCTS}?cat={self.active_category_id}")

    @rx.event
    def open_add_category(self, parent_id: Optional[int] = None):
        if not self.has_permission(Action.CATEGORIES_CREATE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        self.cat_dialog_mode = "add"
        self.cat_dialog_tab = "info"
        self.cat_id = 0
        self.cat_title = ""
        self.cat_description = ""
        self.cat_parent_id = str(parent_id) if parent_id else NONE
        self.cat_parent_options = ProductCategoryService().get_parent_options()
        self.history_entries = []
        self.history_has_more = False
        self.cat_dialog_open = True

    @rx.event
    def open_edit_category(self, cat_id: int):
        if not any(
            self.has_permission(a)
            for a in (
                Action.CATEGORIES_EDIT,
                Action.CATEGORIES_VIEW,
                Action.CATEGORIES_DELETE,
                Action.CATEGORIES_HISTORY,
            )
        ):
            return rx.toast.error("У Вас немає дозволу на перегляд цієї категорії!")
        cat = ProductCategoryService().get_by_id(cat_id)
        if cat is None:
            return rx.toast.error("Категорію не знайдено!")
        self.cat_dialog_mode = "edit"
        self.cat_dialog_tab = "info"
        self.cat_id = cat.id
        self.cat_title = cat.title or ""
        self.cat_description = cat.description or ""
        self.cat_parent_id = str(cat.id_parent) if cat.id_parent is not None else NONE
        self.cat_parent_options = ProductCategoryService().get_parent_options(exclude_id=cat.id)
        self._load_history(cat.id)
        self.cat_dialog_open = True

    @rx.event
    def set_cat_dialog_open(self, value: bool):
        self.cat_dialog_open = value

    @rx.event
    def set_cat_dialog_tab(self, value: str):
        if value:
            self.cat_dialog_tab = value

    @rx.event
    def set_cat_title(self, value: str):
        self.cat_title = value

    @rx.event
    def set_cat_description(self, value: str):
        self.cat_description = value

    @rx.event
    def set_cat_parent_id(self, value: str):
        self.cat_parent_id = value or NONE

    @rx.event
    async def save_category(self):
        title = self.cat_title.strip()
        if not title:
            yield rx.toast.warning("Вкажіть назву категорії!")
            return

        parent_id = int(self.cat_parent_id) if self.cat_parent_id not in ("", NONE) else None
        svc = ProductCategoryService()

        actor_login = self.user.login if self.user is not None else ""
        try:
            if self.cat_dialog_mode == "add":
                if not self.has_permission(Action.CATEGORIES_CREATE):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                created = svc.add_one(
                    ProductCategory(
                        title=title,
                        description=self.cat_description.strip() or None,
                        id_parent=parent_id,
                    ),
                    actor_login,
                )
                self.active_category_id = str(created.id)
                toast_msg = "Категорію успішно створено!"
            else:
                if not self.has_permission(Action.CATEGORIES_EDIT):
                    yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
                    return
                svc.edit_one(
                    ProductCategory(
                        id=self.cat_id,
                        title=title,
                        description=self.cat_description.strip() or None,
                        id_parent=parent_id,
                    ),
                    actor_login,
                )
                toast_msg = "Категорію успішно оновлено!"
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час збереження категорії сталася помилка.")
            return

        self.cat_dialog_open = False
        self._reload_sidebar_data()
        if self.router.url.path == routes.CATALOG_PRODUCTS:
            from TrifleSklad.states.product import ListProductsState

            products_state = await self.get_state(ListProductsState)
            products_state.refresh_after_category_change(self.active_category_id)
        yield rx.toast.success(toast_msg)

    @rx.event
    def request_delete_category(self):
        if not self.has_permission(Action.CATEGORIES_DELETE):
            return rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
        if self.cat_id <= 0:
            return
        allowed, reason = ProductCategoryService().can_delete(self.cat_id)
        self.cat_delete_allowed = allowed
        self.cat_delete_reason = reason
        self.cat_delete_open = True

    @rx.event
    def set_cat_delete_open(self, value: bool):
        self.cat_delete_open = value

    @rx.event
    async def confirm_delete_category(self):
        if not self.has_permission(Action.CATEGORIES_DELETE):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        actor_login = self.user.login if self.user is not None else ""
        try:
            ok = ProductCategoryService().delete_one(self.cat_id, actor_login)
        except ServiceError as e:
            yield rx.toast.warning(str(e))
            return
        except Exception:
            yield rx.toast.error("Під час видалення категорії сталася помилка.")
            return

        if not ok:
            yield rx.toast.error("Категорію не знайдено.")
            self.cat_delete_open = False
            return

        if self.active_category_id == str(self.cat_id):
            self.active_category_id = "all"
        self.cat_delete_open = False
        self.cat_dialog_open = False
        self._reload_sidebar_data()
        if self.router.url.path == routes.CATALOG_PRODUCTS:
            from TrifleSklad.states.product import ListProductsState

            products_state = await self.get_state(ListProductsState)
            products_state.refresh_after_category_change(self.active_category_id)
        yield rx.toast.success("Категорію видалено!")
