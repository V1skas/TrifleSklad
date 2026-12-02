import reflex as rx

from TrifleSklad.states.category import (
    AddCategoriesState,
    EditCategoriesState,
    ListCategoriesState,
    ViewCategoriesState,
)
from TrifleSklad.views.auth import require_login


def _redirect_skeleton() -> rx.Component:
    return rx.center(rx.spinner(size="3"), width="100%", min_height="40vh")


@require_login
def list_page() -> rx.Component:
    return rx.box(_redirect_skeleton(), on_mount=ListCategoriesState.on_load, width="100%")


@require_login
def add_page() -> rx.Component:
    return rx.box(_redirect_skeleton(), on_mount=AddCategoriesState.on_load, width="100%")


@require_login
def edit_page() -> rx.Component:
    return rx.box(_redirect_skeleton(), on_mount=EditCategoriesState.on_load, width="100%")


@require_login
def view_page() -> rx.Component:
    return rx.box(_redirect_skeleton(), on_mount=ViewCategoriesState.on_load, width="100%")
