import reflex as rx

from TrifleSklad.actions import Action
from TrifleSklad.services.catalog_dto import PaymentTypeRow
from TrifleSklad.states.payment_type import (
    AddPaymentTypeState,
    EditPaymentTypeState,
    ListPaymentTypeState,
    ViewPaymentTypeState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper


def _table_row(item: PaymentTypeRow) -> rx.Component:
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
                    ListPaymentTypeState.get_user_actions.contains(Action.PAYMENT_TYPE_HISTORY),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("history", size=14),
                            variant="ghost",
                            color_scheme="gray",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListPaymentTypeState.open_history_modal(item.id, item.title),
                            ],
                        ),
                        content="Історія змін",
                    ),
                ),
                rx.cond(
                    ListPaymentTypeState.get_user_actions.contains(Action.PAYMENT_TYPE_EDIT),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("pencil", size=14),
                            variant="ghost",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListPaymentTypeState.open_edit_modal(item.id),
                            ],
                        ),
                        content="Редагувати",
                    ),
                ),
                rx.cond(
                    ListPaymentTypeState.get_user_actions.contains(Action.PAYMENT_TYPE_DELETE),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("trash-2", size=14),
                            variant="ghost",
                            color_scheme="red",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListPaymentTypeState.open_delete_modal(item.id, item.title),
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
        cursor=rx.cond(ListPaymentTypeState.can_click_row, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListPaymentTypeState.on_row_click(item.id, item.title),
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("Назва", align="left", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Опис", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Постачань", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Дії", align="right", color=rx.color("accent", 2), width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListPaymentTypeState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def _form_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(
                rx.cond(
                    ListPaymentTypeState.form_mode == "add",
                    "Додавання типу оплати",
                    "Редагування типу оплати",
                )
            ),
            rx.vstack(
                rx.text("*Назва", size="2", weight="medium"),
                controls.input_field(
                    value=ListPaymentTypeState.form_title,
                    on_change=ListPaymentTypeState.set_form_title,
                    placeholder="Назва",
                    width="100%",
                ),
                rx.text("Опис", size="2", weight="medium"),
                controls.text_area_field(
                    value=ListPaymentTypeState.form_description,
                    on_change=ListPaymentTypeState.set_form_description,
                    placeholder="Опис",
                    width="100%",
                ),
                rx.hstack(
                    rx.switch(
                        checked=ListPaymentTypeState.form_is_default,
                        on_change=ListPaymentTypeState.set_form_is_default,
                    ),
                    rx.text("За замовчуванням для рухів", size="2"),
                    align="center",
                    spacing="2",
                    padding_top="0.25rem",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Скасувати",
                        on_click=ListPaymentTypeState.set_form_open(False),
                    ),
                    controls.dialog_confirm_button(
                        "Зберегти",
                        on_click=ListPaymentTypeState.save_modal,
                    ),
                ),
                spacing="2",
                width="100%",
            ),
            width="28em",
            max_width="95vw",
        ),
        open=ListPaymentTypeState.form_open,
        on_open_change=ListPaymentTypeState.set_form_open,
    )


def _history_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(f"Історія: {ListPaymentTypeState.history_title}"),
            rx.vstack(
                rx.scroll_area(
                    history_block(ListPaymentTypeState),
                    scrollbars="vertical",
                    max_height="24rem",
                    width="100%",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Закрити",
                        on_click=ListPaymentTypeState.set_history_open(False),
                    ),
                ),
                spacing="2",
                width="100%",
            ),
            width="36em",
            max_width="95vw",
        ),
        open=ListPaymentTypeState.history_open,
        on_open_change=ListPaymentTypeState.set_history_open,
    )


def list_page_content() -> rx.Component:
    return rx.vstack(
        rx.cond(
            ListPaymentTypeState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Типи оплат відсутні",
                "Додайте перший тип оплати для оформлення постачань.",
                icon_name="credit-card",
            ),
        ),
        _form_dialog(),
        _history_dialog(),
        catalog_ui.safe_delete_dialog(
            is_open=ListPaymentTypeState.delete_open,
            on_open_change=ListPaymentTypeState.set_delete_open,
            title="Видалення типу оплати",
            item_name=ListPaymentTypeState.delete_title,
            can_delete=ListPaymentTypeState.delete_allowed,
            blocked_reason=ListPaymentTypeState.delete_reason,
            on_confirm=ListPaymentTypeState.confirm_delete,
        ),
        spacing="3",
        width="100%",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Типи оплат",
            rx.cond(
                ListPaymentTypeState.get_user_actions.contains(Action.PAYMENT_TYPE_CREATE),
                controls.button_primary("Створити", on_click=ListPaymentTypeState.open_add_modal),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListPaymentTypeState.in_progress, height="100%"),
        on_mount=ListPaymentTypeState.on_load,
    )


def _redirect_skeleton(on_mount) -> rx.Component:
    return rx.box(
        rx.center(rx.spinner(size="3"), width="100%", min_height="40vh"),
        on_mount=on_mount,
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return _redirect_skeleton(AddPaymentTypeState.on_load)


@require_login
def edit_page() -> rx.Component:
    return _redirect_skeleton(EditPaymentTypeState.on_load)


@require_login
def view_page() -> rx.Component:
    return _redirect_skeleton(ViewPaymentTypeState.on_load)
