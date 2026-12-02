import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.states.app import AppState
from TrifleSklad.states.catalog_sidebar import CatalogSidebarState


async def _redirect_to_products(state: AppState, cat_id: str = ""):
    sidebar = await state.get_state(CatalogSidebarState)
    sidebar.catalog_tree_open = True
    if cat_id and cat_id.isdigit():
        sidebar.active_category_id = cat_id
        return rx.redirect(f"{routes.CATALOG_PRODUCTS}?cat={cat_id}", replace=True)
    sidebar.active_category_id = "all"
    return rx.redirect(routes.CATALOG_PRODUCTS, replace=True)


class ListCategoriesState(AppState):
    @rx.event
    async def on_load(self):
        guard = self.access_guard_any(Action.CATEGORIES_LIST, Action.PRODUCTS_LIST)
        if guard is not None:
            return guard
        return await _redirect_to_products(self)


class AddCategoriesState(AppState):
    @rx.event
    async def on_load(self):
        guard = self.access_guard_any(Action.CATEGORIES_CREATE, Action.PRODUCTS_LIST)
        if guard is not None:
            return guard
        return await _redirect_to_products(self)


class EditCategoriesState(AppState):
    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard_any(Action.CATEGORIES_EDIT, Action.PRODUCTS_LIST)
        if guard is not None:
            return guard
        return await _redirect_to_products(self, id)


class ViewCategoriesState(AppState):
    @rx.event
    async def on_load(self, id: str = ""):
        id = id or self._route_param("id", "")
        guard = self.access_guard_any(Action.CATEGORIES_VIEW, Action.PRODUCTS_LIST)
        if guard is not None:
            return guard
        return await _redirect_to_products(self, id)
