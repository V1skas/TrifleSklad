from typing import Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action as ActionEnum
from TrifleSklad.models import Request
from TrifleSklad.movement.products.frontend import index as products
from TrifleSklad.states.request import (
    AddRequestsState,
    EditRequestsState,
    ListRequestsState,
    ProcessRequestsState,
    ViewRequestsState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import (
    NESTED_DETAIL_TABLE,
    NESTED_DETAIL_TD,
    NESTED_DETAIL_TH,
    NESTED_DETAIL_THEAD,
    header_subpage,
    page_wrapper,
    titled_section,
)

_TD_TIGHT = {**NESTED_DETAIL_TD, "width": "1%", "white_space": "nowrap"}
_TH_TIGHT = {**NESTED_DETAIL_TH, "width": "1%", "white_space": "nowrap"}


def request_units_subtable(units_var) -> rx.Component:
    """Вкладена таблиця конкретних одиниць ТМЦ позиції заявки (на сирому rx.el.table)."""
    return rx.el.table(
        rx.el.thead(
            rx.el.tr(
                rx.el.th("ID ТМЦ", style=_TH_TIGHT),
                rx.el.th("Серійний номер", style=NESTED_DETAIL_TH),
                rx.el.th("Залишок", style=_TH_TIGHT),
                rx.el.th("Склад", style=NESTED_DETAIL_TH),
                rx.el.th("Власник", style=NESTED_DETAIL_TH),
            ),
            style=NESTED_DETAIL_THEAD,
        ),
        rx.el.tbody(
            rx.foreach(
                units_var,
                lambda u: rx.el.tr(
                    rx.el.td(u[0], style=_TD_TIGHT),
                    rx.el.td(u[1], style=NESTED_DETAIL_TD),
                    rx.el.td(u[2], style=_TD_TIGHT),
                    rx.el.td(u[3], style=NESTED_DETAIL_TD),
                    rx.el.td(u[4], style=NESTED_DETAIL_TD),
                ),
            ),
        ),
        style=NESTED_DETAIL_TABLE,
    )


def request_positions_table(rows_var, toggle_event, qty_col_title: str = "Кількість") -> rx.Component:
    """Таблиця позицій заявки з розкриттям конкретних одиниць."""
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("", width="1%", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Позиція", color=rx.color("accent", 2)),
                rx.table.column_header_cell(qty_col_title, color=rx.color("accent", 2)),
                rx.table.column_header_cell("Конкретне ТМЦ", color=rx.color("accent", 2)),
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(
            rx.foreach(
                rows_var,
                lambda r: rx.fragment(
                    rx.table.row(
                        rx.table.cell(
                            rx.cond(
                                r[4],
                                rx.icon(
                                    "chevron-down",
                                    size=16,
                                    color=rx.color("accent", 9),
                                    style={
                                        "transform": rx.cond(r[5], "rotate(0deg)", "rotate(-90deg)"),
                                        "transition": "transform 0.15s",
                                    },
                                ),
                                rx.text("", width="16px"),
                            ),
                            width="1%",
                            white_space="nowrap",
                        ),
                        rx.table.cell(r[1]),
                        rx.table.cell(r[2]),
                        rx.table.cell(
                            rx.cond(
                                r[4],
                                rx.badge(
                                    r[3],
                                    color_scheme="blue",
                                    variant="soft",
                                    size="1",
                                ),
                                rx.text("—", color="gray"),
                            ),
                        ),
                        cursor=rx.cond(r[4], "pointer", "default"),
                        on_click=rx.cond(r[4], toggle_event(r[0]), None),
                        _hover=rx.cond(r[4], {"background_color": rx.color("accent", 3)}, {}),
                    ),
                    rx.cond(
                        r[4] & r[5],
                        rx.table.row(
                            rx.table.cell(
                                request_units_subtable(r[6]),
                                custom_attrs={"colSpan": "4"},
                                padding="0.5em",
                            ),
                        ),
                    ),
                ),
            ),
        ),
        variant="surface",
        width="100%",
    )


# ----- LIST -----
def _filter_card() -> rx.Component:
    return rx.cond(
        ListRequestsState.is_filter_open,
        rx.card(
            rx.vstack(
                controls.filter_group(
                    "Статус",
                    rx.hstack(
                        rx.foreach(
                            ListRequestsState.statuses_for_filter,
                            lambda s: rx.checkbox(
                                s[1],
                                checked=s[2],
                                on_change=lambda checked: ListRequestsState.set_status(s[0], checked),
                            ),
                        ),
                        spacing="5",
                        wrap="wrap",
                        align="center",
                    ),
                    height="auto",
                ),
                controls.filter_actions(
                    rx.button("Скинути", variant="soft", color_scheme="gray", on_click=ListRequestsState.reset_filters),
                ),
                spacing="3",
                width="100%",
            ),
            width="100%",
        ),
    )


def _pagination() -> rx.Component:
    return rx.hstack(
        rx.button("Назад", variant="soft", on_click=ListRequestsState.current_page_decrement),
        controls.input_field(
            value=ListRequestsState.get_current_page,
            on_change=ListRequestsState.on_change_current_page,
            type="number", min="1", max=ListRequestsState.get_all_pages,
            width="5em", text_align="center",
        ),
        rx.text("/"),
        rx.text(ListRequestsState.get_all_pages),
        rx.button("Вперед", variant="soft", on_click=ListRequestsState.current_page_increment),
        spacing="2", align="center", justify="center", width="100%",
    )


def _list_row(item: Tuple[int, Request]) -> rx.Component:
    return rx.table.row(
        rx.table.cell(item[1].id),
        rx.table.row_header_cell(item[1].date, align="left"),
        rx.table.cell(ListRequestsState.type_titles[item[1].type]),
        rx.table.cell(rx.cond(item[1].author.worker, item[1].author.worker.fio, item[1].author.login)),
        rx.table.cell(ListRequestsState.status_titles[item[1].status]),
        on_click=rx.redirect(routes.CATALOG_REQUESTS_VIEW_ID + item[1].id.to_string()),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 3)},
    )


def _list_table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                rx.table.column_header_cell("№", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Дата", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Тип", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Складач", color=rx.color("accent", 2)),
                rx.table.column_header_cell("Статус", color=rx.color("accent", 2)),
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListRequestsState.get_items, _list_row)),
        variant="surface",
        width="100%",
    )


def list_page_content() -> rx.Component:
    return rx.vstack(
        _filter_card(),
        rx.cond(ListRequestsState.has_items, _list_table(), controls.empty_placeholder()),
        _pagination(),
        spacing="3",
        width="100%",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Заявки",
            rx.button(rx.icon("filter", size=16), "Фільтр", variant="ghost", size="3", on_click=ListRequestsState.toggle_filter),
            rx.cond(
                ListRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_CREATE),
                rx.button("Додати", variant="ghost", size="3", on_click=ListRequestsState.on_click_add),
            ),
            width="100%",
        ),
        list_page_content(),
        on_mount=ListRequestsState.on_load,
    )


def _unit_selector_card(state, u) -> rx.Component:
    return rx.card(
        rx.hstack(
            rx.checkbox(
                checked=u[7],
                pointer_events="none",
                size="2",
            ),
            rx.vstack(
                rx.hstack(
                    rx.badge(f"ID: {u[0]}", variant="surface", size="1"),
                    rx.cond(
                        u[1] != "—",
                        rx.badge(u[1], variant="soft", color_scheme="gray", size="1"),
                    ),
                    rx.spacer(),
                    rx.badge(u[2], variant="solid", color_scheme="blue", size="1"),
                    width="100%",
                    align="center",
                ),
                rx.hstack(
                    rx.hstack(
                        rx.icon("warehouse", size=13, color=rx.color("gray", 10)),
                        rx.text(u[5], size="1", color=rx.color("gray", 11)),
                        spacing="1",
                        align="center",
                    ),
                    rx.hstack(
                        rx.icon("user", size=13, color=rx.color("gray", 10)),
                        rx.text(u[6], size="1", color=rx.color("gray", 11)),
                        spacing="1",
                        align="center",
                    ),
                    spacing="3",
                    align="center",
                    wrap="wrap",
                ),
                spacing="1",
                width="100%",
                align="stretch",
            ),
            spacing="3",
            align="center",
            width="100%",
        ),
        padding="0.5em 0.7em",
        width="100%",
        cursor="pointer",
        style={
            "border": rx.cond(
                u[7],
                f"1px solid {rx.color('accent', 8)}",
                f"1px solid {rx.color('gray', 4)}",
            ),
            "background_color": rx.cond(
                u[7],
                rx.color("accent", 2),
                "inherit",
            ),
            "transition": "all 0.15s ease",
        },
        on_click=state.toggle_position_unit_click(u[0]),
    )


# ----- ADD / EDIT (спільна форма) -----
def _position_dialog(state) -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Додавання позиції"),
            rx.vstack(
                rx.text("*Найменування з каталогу:", size="2"),
                rx.popover.root(
                    rx.popover.trigger(
                        rx.button(
                            rx.text(
                                rx.cond(
                                    state.new_position_catalog_title != "",
                                    state.new_position_catalog_title,
                                    "Оберіть позицію",
                                ),
                                size="2",
                                color=rx.cond(
                                    state.new_position_catalog_title != "",
                                    "inherit",
                                    rx.color("gray", 9),
                                ),
                                overflow="hidden",
                                text_overflow="ellipsis",
                                white_space="nowrap",
                            ),
                            rx.spacer(),
                            rx.icon("chevrons-up-down", size=16, color=rx.color("gray", 9)),
                            variant="surface",
                            color_scheme="gray",
                            width="100%",
                            justify="start",
                            style={
                                "border": f"1px solid {rx.color('gray', 6)}",
                                "font_weight": "normal",
                            },
                        ),
                    ),
                    rx.popover.content(
                        rx.vstack(
                            rx.card(
                                rx.vstack(
                                    controls.search_field(
                                        placeholder="Пошук за назвою",
                                        value=state.search_catalog,
                                        on_change=state.set_search_catalog,
                                        width="100%",
                                        size="2",
                                    ),
                                    rx.select.root(
                                        rx.select.trigger(
                                            placeholder="Всі категорії",
                                            width="100%",
                                            size="2",
                                        ),
                                        rx.select.content(
                                            rx.foreach(
                                                state.catalog_category_options,
                                                lambda c: rx.select.item(c[0], value=c[1]),
                                            ),
                                        ),
                                        value=state.filter_catalog_category,
                                        on_change=state.set_filter_catalog_category,
                                        width="100%",
                                        size="2",
                                    ),
                                    spacing="2",
                                    width="100%",
                                ),
                                padding="0.6em",
                                width="100%",
                                style={
                                    "background_color": rx.color("gray", 3),
                                    "border": f"1px solid {rx.color('gray', 5)}",
                                },
                            ),
                            rx.scroll_area(
                                rx.vstack(
                                    rx.foreach(
                                        state.filtered_catalog,
                                        lambda c: rx.box(
                                            rx.hstack(
                                                rx.text(
                                                    c[0],
                                                    size="2",
                                                    weight=rx.cond(
                                                        state.new_position_catalog == c[1],
                                                        "bold",
                                                        "regular",
                                                    ),
                                                ),
                                                rx.spacer(),
                                                rx.cond(
                                                    state.new_position_catalog == c[1],
                                                    rx.icon(
                                                        "check",
                                                        size=16,
                                                        color=rx.color("accent", 9),
                                                    ),
                                                ),
                                                width="100%",
                                                align="center",
                                            ),
                                            padding="0.4em 0.6em",
                                            border_radius="var(--radius-2)",
                                            cursor="pointer",
                                            background_color=rx.cond(
                                                state.new_position_catalog == c[1],
                                                rx.color("accent", 3),
                                                "transparent",
                                            ),
                                            _hover={"background_color": rx.color("accent", 4)},
                                            on_click=state.select_catalog_position(c[1]),
                                            width="100%",
                                        ),
                                    ),
                                    spacing="1",
                                    width="100%",
                                ),
                                type="auto",
                                scrollbars="vertical",
                                style={"max_height": "16em", "width": "100%"},
                            ),
                            spacing="2",
                            width="100%",
                        ),
                        width="30em",
                        max_width="90vw",
                    ),
                    open=state.is_catalog_popover_open,
                    on_open_change=state.set_catalog_popover_open,
                ),
                rx.cond(
                    state.new_position_catalog != "",
                    rx.vstack(
                        rx.hstack(
                            rx.text(
                                "Конкретне ТМЦ зі складу (необов'язково):",
                                size="2",
                                weight="medium",
                            ),
                            rx.spacer(),
                            rx.cond(
                                state.has_selected_units,
                                rx.badge(
                                    f"Обрано: {state.selected_units_count}",
                                    color_scheme="green",
                                    variant="soft",
                                    size="1",
                                ),
                            ),
                            width="100%",
                            align="center",
                        ),
                        rx.cond(
                            state.has_available_units,
                            rx.vstack(
                                rx.cond(
                                    state.is_source_locked,
                                    rx.callout(
                                        rx.hstack(
                                            rx.icon("lock", size=14),
                                            rx.text(
                                                f"Зафіксовано склад та власника: {state.locked_source_label}",
                                                size="1",
                                            ),
                                            spacing="2",
                                            align="center",
                                        ),
                                        color_scheme="amber",
                                        size="1",
                                        width="100%",
                                    ),
                                    rx.grid(
                                        rx.select.root(
                                            rx.select.trigger(placeholder="Всі склади", width="100%", size="2"),
                                            rx.select.content(
                                                rx.foreach(
                                                    state.unit_storage_options,
                                                    lambda s: rx.select.item(s[0], value=s[1]),
                                                ),
                                            ),
                                            value=state.unit_filter_storage,
                                            on_change=state.set_unit_filter_storage,
                                            size="2",
                                        ),
                                        rx.select.root(
                                            rx.select.trigger(placeholder="Всі власники", width="100%", size="2"),
                                            rx.select.content(
                                                rx.foreach(
                                                    state.unit_owner_options,
                                                    lambda o: rx.select.item(o[0], value=o[1]),
                                                ),
                                            ),
                                            value=state.unit_filter_owner,
                                            on_change=state.set_unit_filter_owner,
                                            size="2",
                                        ),
                                        columns="2",
                                        spacing="2",
                                        width="100%",
                                    ),
                                ),
                                controls.search_field(
                                    placeholder="Пошук за ID, s/n, складом або власником",
                                    value=state.search_unit,
                                    on_change=state.set_search_unit,
                                    width="100%",
                                ),
                                rx.scroll_area(
                                    rx.vstack(
                                        rx.foreach(
                                            state.filtered_available_units,
                                            lambda u: _unit_selector_card(state, u),
                                        ),
                                        spacing="2",
                                        width="100%",
                                        align="stretch",
                                    ),
                                    type="auto",
                                    scrollbars="vertical",
                                    style={"max_height": "14em", "width": "100%"},
                                ),
                                spacing="2",
                                width="100%",
                            ),
                            rx.text(
                                "На складах немає доступних одиниць цієї позиції",
                                size="1",
                                color="gray",
                            ),
                        ),
                        spacing="1",
                        width="100%",
                        align="stretch",
                    ),
                ),
                rx.text("Кількість цілих одиниць:", size="2"),
                controls.input_field(
                    type="number", min="0", placeholder="Цілих", width="100%",
                    value=state.new_position_count,
                    on_change=state.set_new_position_count,
                    disabled=state.has_selected_units,
                ),
                rx.cond(
                    state.new_position_is_divisible & ~state.new_position_no_fixed_capacity,
                    rx.vstack(
                        rx.text(f"Частина (1..{state.new_position_max_part} {state.new_position_unit}):", size="2"),
                        controls.input_field(
                            type="number", min="1", placeholder="Частина", width="100%",
                            value=state.new_position_part,
                            on_change=state.set_new_position_part,
                        ),
                        rx.text(f"Ємність однієї одиниці: {state.new_position_capacity_label} {state.new_position_unit}.", size="1", color="gray"),
                        spacing="1", width="100%", align="stretch",
                    ),
                ),
                rx.cond(
                    state.new_position_no_fixed_capacity,
                    rx.text(
                        f"Ємність одиниці: ∞ ({state.new_position_unit}). Заявка — лише цілими одиницями.",
                        size="1", color="gray",
                    ),
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button("Скасувати", on_click=state.set_position_dialog_open(False)),
                    controls.dialog_confirm_button("Додати", on_click=state.add_position),
                ),
                spacing="2",
                width="100%",
            ),
            width="34em",
        ),
        open=state.is_position_dialog_open,
        on_open_change=state.set_position_dialog_open,
    )


def _positions_editor(state) -> rx.Component:
    return rx.vstack(
        rx.hstack(
            rx.text("Позиції ТМЦ:", weight="bold"),
            rx.spacer(),
            rx.button(
                rx.icon("plus", size=16),
                "Додати позицію",
                type="button",
                variant="soft",
                size="2",
                on_click=state.open_position_dialog,
            ),
            width="100%",
            align="center",
        ),
        _position_dialog(state),
        rx.cond(
            state.has_positions,
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        rx.table.column_header_cell("", width="1%", color=rx.color("accent", 2)),
                        rx.table.column_header_cell("Позиція", color=rx.color("accent", 2)),
                        rx.table.column_header_cell("Кількість", color=rx.color("accent", 2)),
                        rx.table.column_header_cell("Конкретне ТМЦ", color=rx.color("accent", 2)),
                        rx.table.column_header_cell("", color=rx.color("accent", 2), width="1%"),
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(
                    rx.foreach(
                        state.positions_rows,
                        lambda p: rx.fragment(
                            rx.table.row(
                                rx.table.cell(
                                    rx.cond(
                                        p[5],
                                        rx.icon(
                                            "chevron-down",
                                            size=16,
                                            color=rx.color("accent", 9),
                                            style={
                                                "transform": rx.cond(p[6], "rotate(0deg)", "rotate(-90deg)"),
                                                "transition": "transform 0.15s",
                                            },
                                        ),
                                        rx.text("", width="16px"),
                                    ),
                                    width="1%",
                                    white_space="nowrap",
                                    cursor=rx.cond(p[5], "pointer", "default"),
                                    on_click=rx.cond(p[5], state.toggle_position_expand(p[1]), None),
                                ),
                                rx.table.cell(
                                    p[2],
                                    cursor=rx.cond(p[5], "pointer", "default"),
                                    on_click=rx.cond(p[5], state.toggle_position_expand(p[1]), None),
                                ),
                                rx.table.cell(
                                    p[3],
                                    cursor=rx.cond(p[5], "pointer", "default"),
                                    on_click=rx.cond(p[5], state.toggle_position_expand(p[1]), None),
                                ),
                                rx.table.cell(
                                    rx.cond(
                                        p[5],
                                        rx.badge(
                                            p[4],
                                            color_scheme="blue",
                                            variant="soft",
                                            size="1",
                                        ),
                                        rx.text("—", color="gray"),
                                    ),
                                    cursor=rx.cond(p[5], "pointer", "default"),
                                    on_click=rx.cond(p[5], state.toggle_position_expand(p[1]), None),
                                ),
                                rx.table.cell(
                                    rx.button(
                                        "Видалити",
                                        color_scheme="red",
                                        size="1",
                                        on_click=state.remove_position(p[0]),
                                    ),
                                    width="1%",
                                    white_space="nowrap",
                                ),
                                _hover=rx.cond(p[5], {"background_color": rx.color("accent", 3)}, {}),
                            ),
                            rx.cond(
                                p[5] & p[6],
                                rx.table.row(
                                    rx.table.cell(
                                        request_units_subtable(p[7]),
                                        custom_attrs={"colSpan": "5"},
                                        padding="0.5em",
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
                variant="surface",
                width="100%",
            ),
            rx.text("Позицій не додано", color="gray"),
        ),
        spacing="2",
        width="100%",
    )


def _request_form(state) -> rx.Component:
    return rx.vstack(
        titled_section(
            "Загальна інформація",
            rx.text("*Тип заявки:"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть тип", width="100%"),
                rx.select.content(rx.foreach(state.type_options, lambda t: rx.select.item(t[1], value=t[0])), width="100%"),
                value=state.request_type,
                on_change=state.set_request_type,
                width="100%",
            ),
            rx.cond(
                state.is_issue_type,
                rx.vstack(
                    rx.text("*Отримувач:"),
                    rx.select.root(
                        rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                        rx.select.content(rx.foreach(state.list_workers, lambda w: rx.select.item(w[0], value=w[1])), width="100%"),
                        value=state.id_responsible,
                        on_change=state.set_id_responsible,
                        width="100%",
                    ),
                    rx.text("*Призначення (площадка/відділ):"),
                    rx.select.root(
                        rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                        rx.select.content(rx.foreach(state.list_destinations, lambda d: rx.select.item(d[0], value=d[1])), width="100%"),
                        value=state.id_destination_storage,
                        on_change=state.set_id_destination_storage,
                        width="100%",
                    ),
                    spacing="2", width="100%", align="stretch",
                ),
            ),
            rx.text("Коментар:"),
            controls.text_area_field(value=state.comment, on_change=state.set_comment, width="100%"),
        ),
        titled_section("Товари", _positions_editor(state)),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Заявки/Додавання",
            rx.cond(
                AddRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_CREATE),
                rx.button("Зберегти", variant="ghost", size="3", on_click=AddRequestsState.on_save),
            ),
            left=controls.button_back(routes.CATALOG_REQUESTS, label="Скасувати"),
            width="100%",
        ),
        _request_form(AddRequestsState),
        on_mount=AddRequestsState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Заявки/Редагування",
            rx.cond(
                EditRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_EDIT),
                rx.button("Зберегти", variant="ghost", size="3", on_click=EditRequestsState.on_save),
            ),
            left=controls.button_back(routes.CATALOG_REQUESTS, label="Скасувати"),
            width="100%",
        ),
        _request_form(EditRequestsState),
    )


# ----- VIEW -----
def _view_positions_table() -> rx.Component:
    return request_positions_table(
        ViewRequestsState.positions_rows,
        ViewRequestsState.toggle_position_expand,
        qty_col_title="Кількість",
    )


def view_page_content() -> rx.Component:
    return rx.vstack(
        rx.text(f"Тип: {ViewRequestsState.type_title}"),
        rx.text(f"Складач: {ViewRequestsState.author_name}"),
        rx.cond(
            ViewRequestsState.item.type == 4,
            rx.vstack(
                rx.text(f"Отримувач: {ViewRequestsState.responsible_name}"),
                rx.text(f"Призначення: {ViewRequestsState.destination_name}"),
                spacing="2", align="stretch", width="100%",
            ),
        ),
        rx.text(f"Статус: {ViewRequestsState.status_title}"),
        rx.text(f"Коментар: {ViewRequestsState.comment_display}"),
        rx.text("Позиції:", weight="bold"),
        _view_positions_table(),
        rx.cond(
            ViewRequestsState.is_completed,
            rx.hstack(
                rx.text("Сформований рух:", weight="bold"),
                rx.link(
                    f"{ViewRequestsState.type_title} №{ViewRequestsState.item.id_movement}",
                    on_click=rx.redirect(ViewRequestsState.movement_link),
                    cursor="pointer",
                    color=rx.color("accent", 11),
                ),
                spacing="2",
            ),
        ),
        history_block(ViewRequestsState),
        spacing="3", align="stretch", width="100%",
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Заявки/Перегляд",
            rx.cond(
                ViewRequestsState.can_process,
                rx.button("Обробити", variant="ghost", size="3", color_scheme="green", on_click=ViewRequestsState.on_click_process),
            ),
            rx.cond(
                ViewRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_EDIT) & (ViewRequestsState.is_completed == False),
                rx.button("Редагувати", variant="ghost", size="3", on_click=ViewRequestsState.on_click_edit),
            ),
            rx.cond(
                ViewRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_DELETE) & (ViewRequestsState.is_completed == False),
                controls.delete_with_confirm(
                    on_confirm=ViewRequestsState.on_click_delete,
                    trigger=rx.button("Видалити", variant="ghost", size="3", color_scheme="red"),
                ),
            ),
            left=controls.button_back(routes.CATALOG_REQUESTS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewRequestsState.in_process, height="100%"),
    )


# ----- PROCESS -----
def _process_required_table() -> rx.Component:
    return request_positions_table(
        ProcessRequestsState.required_rows,
        ProcessRequestsState.toggle_position_expand,
        qty_col_title="Потрібно",
    )


def process_page_content() -> rx.Component:
    return rx.box(
        rx.vstack(
            rx.text(f"Тип: {ProcessRequestsState.type_title}"),
            rx.cond(
                ProcessRequestsState.is_issue,
                rx.vstack(
                    rx.text(f"Отримувач: {ProcessRequestsState.responsible_name}"),
                    rx.text(f"Призначення: {ProcessRequestsState.destination_name}"),
                    spacing="1", align="stretch", width="100%",
                ),
            ),
            rx.text("Потрібно за заявкою:", weight="bold"),
            _process_required_table(),
            rx.divider(),
            rx.text("*Склад:"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(rx.foreach(ProcessRequestsState.list_storages, lambda s: rx.select.item(s[0], value=s[1])), width="100%"),
                value=ProcessRequestsState.id_incoming_storage,
                on_change=ProcessRequestsState.set_id_incoming_storage,
                width="100%",
            ),
            rx.text("*Власник:"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(rx.foreach(ProcessRequestsState.list_owners, lambda o: rx.select.item(o[0], value=o[1])), width="100%"),
                value=ProcessRequestsState.id_incoming_owner,
                on_change=ProcessRequestsState.set_id_incoming_owner,
                width="100%",
            ),
            rx.cond(
                ProcessRequestsState.is_issue == False,
                rx.vstack(
                    rx.text("*Відповідальний за продаж:"),
                    rx.select.root(
                        rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                        rx.select.content(rx.foreach(ProcessRequestsState.list_workers, lambda w: rx.select.item(w[0], value=w[1])), width="100%"),
                        value=ProcessRequestsState.id_responsible,
                        on_change=ProcessRequestsState.set_id_responsible,
                        width="100%",
                    ),
                    spacing="1", align="stretch", width="100%",
                ),
            ),
            products(width="100%"),
            spacing="3", align="stretch", width="100%",
        ),
        width="100%",
    )


@require_login
def process_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Заявки/Обробка",
            rx.cond(
                ProcessRequestsState.get_user_actions.contains(ActionEnum.REQUESTS_PROCESS),
                rx.button("Сформувати рух", variant="ghost", size="3", color_scheme="green", on_click=ProcessRequestsState.process),
            ),
            left=controls.button_back(routes.CATALOG_REQUESTS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(process_page_content(), loading=ProcessRequestsState.in_process, height="100%"),
    )
