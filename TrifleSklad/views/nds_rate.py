import reflex as rx

from TrifleSklad.actions import Action
from TrifleSklad.services.catalog_dto import NdsRateRow
from TrifleSklad.states.nds_rate import (
    AddNdsRateState,
    EditNdsRateState,
    ListNdsRateState,
    ViewNdsRateState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper


def _table_row(item: NdsRateRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(
            rx.hstack(
                rx.text(item.title, weight="medium", size="2"),
                rx.cond(
                    item.is_default,
                    catalog_ui.status_badge("accent", "star", "За замовчуванням"),
                ),
                spacing="2",
                align="center",
            ),
            align="left",
        ),
        rx.table.cell(
            rx.badge(f"{item.rate_label}%", variant="soft", color_scheme="blue", size="1")
        ),
        rx.table.cell(
            rx.text(
                rx.cond(item.description != "", item.description, "—"),
                size="2",
                color=rx.cond(item.description != "", rx.color("gray", 12), rx.color("gray", 9)),
            )
        ),
        rx.table.cell(
            rx.badge(item.admissions_count.to_string(), variant="soft", color_scheme="blue", size="1")
        ),
        rx.table.cell(
            rx.hstack(
                rx.cond(
                    ListNdsRateState.get_user_actions.contains(Action.NDS_RATES_HISTORY),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("history", size=14),
                            variant="ghost",
                            color_scheme="gray",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListNdsRateState.open_history_modal(item.id, item.title),
                            ],
                        ),
                        content="Історія змін",
                    ),
                ),
                rx.cond(
                    ListNdsRateState.get_user_actions.contains(Action.NDS_RATES_EDIT),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("pencil", size=14),
                            variant="ghost",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListNdsRateState.open_edit_modal(item.id),
                            ],
                        ),
                        content="Редагувати",
                    ),
                ),
                rx.cond(
                    ListNdsRateState.get_user_actions.contains(Action.NDS_RATES_DELETE),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("trash-2", size=14),
                            variant="ghost",
                            color_scheme="red",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListNdsRateState.open_delete_modal(item.id, item.title),
                            ],
                        ),
                        content="Видалити",
                    ),
                ),
                spacing="1",
                justify="end",
            ),
            width="1%",
            white_space="nowrap",
        ),
        align="center",
        cursor=rx.cond(ListNdsRateState.can_click_row, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListNdsRateState.on_row_click(item.id, item.title),
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("Назва", align="left", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Ставка", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Опис", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Постачань", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Дії", align="right", color=rx.color("accent", 2), width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListNdsRateState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def _form_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(
                rx.cond(
                    ListNdsRateState.form_mode == "add",
                    "Додавання ставки ПДВ",
                    "Редагування ставки ПДВ",
                )
            ),
            rx.vstack(
                rx.text("*Назва", size="2", weight="medium"),
                controls.input_field(
                    value=ListNdsRateState.form_title,
                    on_change=ListNdsRateState.set_form_title,
                    placeholder="Назва",
                    width="100%",
                ),
                rx.text("Ставка, %", size="2", weight="medium"),
                controls.input_field(
                    type="number",
                    min="0",
                    step="any",
                    value=ListNdsRateState.form_rate_input,
                    on_change=ListNdsRateState.set_form_rate_input,
                    placeholder="0",
                    width="100%",
                ),
                rx.text("Опис", size="2", weight="medium"),
                controls.text_area_field(
                    value=ListNdsRateState.form_description,
                    on_change=ListNdsRateState.set_form_description,
                    placeholder="Опис",
                    width="100%",
                ),
                rx.hstack(
                    rx.switch(
                        checked=ListNdsRateState.form_is_default,
                        on_change=ListNdsRateState.set_form_is_default,
                    ),
                    rx.text("За замовчуванням для рухів", size="2"),
                    align="center",
                    spacing="2",
                    padding_top="0.25rem",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Скасувати",
                        on_click=ListNdsRateState.set_form_open(False),
                    ),
                    controls.dialog_confirm_button(
                        "Зберегти",
                        on_click=ListNdsRateState.save_modal,
                    ),
                ),
                spacing="2",
                width="100%",
            ),
            width="28em",
            max_width="95vw",
        ),
        open=ListNdsRateState.form_open,
        on_open_change=ListNdsRateState.set_form_open,
    )


def _history_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(f"Історія: {ListNdsRateState.history_title}"),
            rx.vstack(
                rx.scroll_area(
                    history_block(ListNdsRateState),
                    scrollbars="vertical",
                    max_height="24rem",
                    width="100%",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Закрити",
                        on_click=ListNdsRateState.set_history_open(False),
                    ),
                ),
                spacing="2",
                width="100%",
            ),
            width="36em",
            max_width="95vw",
        ),
        open=ListNdsRateState.history_open,
        on_open_change=ListNdsRateState.set_history_open,
    )


def list_page_content() -> rx.Component:
    return rx.vstack(
        rx.cond(
            ListNdsRateState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Ставки ПДВ відсутні",
                "Додайте першу ставку ПДВ для оформлення постачань.",
                icon_name="percent",
            ),
        ),
        _form_dialog(),
        _history_dialog(),
        catalog_ui.safe_delete_dialog(
            is_open=ListNdsRateState.delete_open,
            on_open_change=ListNdsRateState.set_delete_open,
            title="Видалення ставки ПДВ",
            item_name=ListNdsRateState.delete_title,
            can_delete=ListNdsRateState.delete_allowed,
            blocked_reason=ListNdsRateState.delete_reason,
            on_confirm=ListNdsRateState.confirm_delete,
        ),
        spacing="3",
        width="100%",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Ставки ПДВ",
            rx.cond(
                ListNdsRateState.get_user_actions.contains(Action.NDS_RATES_CREATE),
                controls.button_primary("Створити", on_click=ListNdsRateState.open_add_modal),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListNdsRateState.in_progress, height="100%"),
        on_mount=ListNdsRateState.on_load,
    )


def _redirect_skeleton(on_mount) -> rx.Component:
    return rx.box(
        rx.center(rx.spinner(size="3"), width="100%", min_height="40vh"),
        on_mount=on_mount,
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return _redirect_skeleton(AddNdsRateState.on_load)


@require_login
def edit_page() -> rx.Component:
    return _redirect_skeleton(EditNdsRateState.on_load)


@require_login
def view_page() -> rx.Component:
    return _redirect_skeleton(ViewNdsRateState.on_load)
