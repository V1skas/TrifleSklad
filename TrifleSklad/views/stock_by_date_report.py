import reflex as rx

from TrifleSklad import routes
from TrifleSklad.movement.list_components import sortable_column_header
from TrifleSklad.states.stock_by_date_report import ALL, StockByDateReportState
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper

State = StockByDateReportState


def _filter_select(
    label: str, value, options, on_change, search_value=None, on_search=None
) -> rx.Component:
    content = []
    if on_search is not None:
        content.append(
            controls.input_field(
                rx.input.slot(rx.icon("search")),
                placeholder="Пошук",
                value=search_value,
                on_change=on_search,
                width="100%",
                margin_bottom="0.5em",
            )
        )
    content.append(rx.select.item("Усі", value=ALL))
    content.append(
        rx.foreach(options, lambda opt: rx.select.item(opt[1], value=opt[0]))
    )
    return controls.filter_group(
        label,
        rx.select.root(
            rx.select.trigger(placeholder="Усі", width="100%"),
            rx.select.content(*content, width="100%"),
            value=value,
            on_change=on_change,
            width="100%",
        ),
    )


def _date_input(value, on_change) -> rx.Component:
    return rx.el.input(
        type="date",
        value=value,
        on_change=on_change,
        border=f"1px solid {rx.color('gray', 7)}",
        border_radius="0.4em",
        padding="0.4em 0.6em",
        background_color=rx.color("gray", 1),
        color=rx.color("gray", 12),
        width="100%",
        min_width="7em",
        flex="1",
    )


def _filter_card() -> rx.Component:
    return rx.card(
        rx.vstack(
            controls.filter_grid(
                controls.filter_group(
                    "Пошук",
                    controls.input_field(
                        rx.input.slot(rx.icon("search")),
                        placeholder="Назва ТМЦ або серійний номер",
                        value=State.search_text,
                        on_change=State.on_change_search_text,
                        width="100%",
                    ),
                    wide=True,
                ),
                controls.filter_group(
                    "Станом на дату",
                    _date_input(State.target_date, State.on_change_target_date),
                ),
                _filter_select(
                    "Категорія",
                    State.filter_category_value,
                    State.list_categories,
                    State.on_change_category,
                ),
                _filter_select(
                    "Місце зберігання",
                    State.filter_storage_value,
                    State.filtered_list_storages,
                    State.on_change_storage,
                    search_value=State.search_storage,
                    on_search=State.on_change_search_storage,
                ),
                controls.filter_group(
                    "Бухгалтерський облік",
                    rx.select.root(
                        rx.select.trigger(placeholder="Усі", width="100%"),
                        rx.select.content(
                            rx.select.item("Усі", value=ALL),
                            rx.select.item("Включені в облік", value="included"),
                            rx.select.item("Поза обліком", value="excluded"),
                            width="100%",
                        ),
                        value=State.filter_accounting,
                        on_change=State.on_change_accounting,
                        width="100%",
                    ),
                ),
            ),
            controls.filter_group(
                "Типи місць зберігання",
                rx.hstack(
                    rx.checkbox(
                        "Склади",
                        checked=State.include_warehouse,
                        on_change=State.on_change_include_warehouse,
                    ),
                    rx.checkbox(
                        "Площадки",
                        checked=State.include_site,
                        on_change=State.on_change_include_site,
                    ),
                    rx.checkbox(
                        "Відділи",
                        checked=State.include_department,
                        on_change=State.on_change_include_department,
                    ),
                    rx.checkbox(
                        "Клієнти",
                        checked=State.include_client,
                        on_change=State.on_change_include_client,
                    ),
                    spacing="5",
                    wrap="wrap",
                    align="center",
                ),
                height="auto",
            ),
            controls.filter_actions(
                rx.button(
                    "Скинути фільтри",
                    variant="soft",
                    type="button",
                    disabled=State.table_loading,
                    on_click=State.reset_filters,
                ),
                rx.button(
                    rx.icon("check", size=16),
                    "Застосувати",
                    type="button",
                    loading=State.table_loading,
                    on_click=State.apply_filters,
                ),
            ),
            spacing="3",
            width="100%",
        ),
        width="100%",
    )


def _export_settings_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Налаштування експорту у .csv"),
            rx.vstack(
                rx.checkbox(
                    "Розбивати кількість по складах",
                    checked=State.export_split_by_storage,
                    on_change=State.set_export_split_by_storage,
                ),
                rx.text(
                    "Якщо увімкнено, для кожної позиції спочатку відображається підсумковий рядок, а нижче — кількість на кожному складі.",
                    size="1",
                    color=rx.color("gray", 11),
                ),
                spacing="2",
                align="start",
                width="100%",
                margin_top="0.5em",
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button(
                        "Скасувати",
                        variant="soft",
                        type="button",
                        on_click=State.set_export_dialog_open(False),
                    )
                ),
                rx.button(
                    rx.icon("download", size=16),
                    "Експортувати",
                    type="button",
                    on_click=State.confirm_export_csv,
                ),
                spacing="3",
                justify="end",
                margin_top="1.2em",
            ),
            max_width="32em",
        ),
        open=State.is_export_dialog_open,
        on_open_change=State.set_export_dialog_open,
    )


def _storages_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            rx.hstack(
                rx.box(
                    controls.dialog_heading(
                        f"Наявність по складах: {State.selected_catalog_title}"
                    ),
                    flex="1",
                ),
                rx.button(
                    rx.icon("download", size=16),
                    "Експорт у .csv",
                    variant="outline",
                    size="2",
                    on_click=State.export_modal_csv,
                    margin_bottom="0.6em",
                ),
                align="center",
                width="100%",
            ),
            rx.cond(
                State.storage_rows.length() > 0,
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            rx.table.column_header_cell(
                                "Місце зберігання", color=rx.color("accent", 2)
                            ),
                            rx.table.column_header_cell(
                                "Одиниць ТМЦ",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                            rx.table.column_header_cell(
                                "Кількість",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                            rx.table.column_header_cell(
                                "Од. виміру",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(
                        rx.foreach(
                            State.storage_rows,
                            lambda st: rx.table.row(
                                rx.table.cell(st[1]),
                                rx.table.cell(
                                    st[2], width="1%", white_space="nowrap"
                                ),
                                rx.table.cell(
                                    st[3], width="1%", white_space="nowrap"
                                ),
                                rx.table.cell(
                                    st[4], width="1%", white_space="nowrap"
                                ),
                                on_click=State.open_units(st[0], st[1]),
                                cursor="pointer",
                                _hover={"background_color": rx.color("accent", 3)},
                            ),
                        ),
                    ),
                    variant="surface",
                    width="100%",
                    margin_top="0.5em",
                ),
                rx.center(
                    rx.text("Даних по складах не знайдено", color="gray"),
                    width="100%",
                    padding="2em",
                ),
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button(
                        "Закрити", on_click=State.close_storages
                    )
                ),
                justify="end",
                margin_top="1em",
            ),
            max_width="50em",
        ),
        open=State.is_storages_open,
        on_open_change=State.set_storages_open,
    )


def _units_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(
                f"Одиниці: {State.selected_catalog_title} — {State.selected_storage_title}"
            ),
            rx.cond(
                State.unit_rows.length() > 0,
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            rx.table.column_header_cell(
                                "ID",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                            rx.table.column_header_cell(
                                "Серійний номер", color=rx.color("accent", 2)
                            ),
                            rx.table.column_header_cell(
                                "Кількість",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                            rx.table.column_header_cell(
                                "Од. виміру",
                                color=rx.color("accent", 2),
                                width="1%",
                                white_space="nowrap",
                            ),
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(
                        rx.foreach(
                            State.unit_rows,
                            lambda unit: rx.table.row(
                                rx.table.cell(
                                    unit[0], width="1%", white_space="nowrap"
                                ),
                                rx.table.cell(unit[1]),
                                rx.table.cell(
                                    unit[2], width="1%", white_space="nowrap"
                                ),
                                rx.table.cell(
                                    unit[3], width="1%", white_space="nowrap"
                                ),
                                on_click=State.open_unit_view(unit[0]),
                                cursor="pointer",
                                _hover={"background_color": rx.color("accent", 3)},
                            ),
                        ),
                    ),
                    variant="surface",
                    width="100%",
                    margin_top="0.5em",
                ),
                rx.center(
                    rx.text("Одиниць не знайдено", color="gray"),
                    width="100%",
                    padding="2em",
                ),
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button("Закрити", on_click=State.set_units_open(False))
                ),
                justify="end",
                margin_top="1em",
            ),
            max_width="48em",
        ),
        open=State.is_units_open,
        on_open_change=State.set_units_open,
    )


def _header(label: str, column: str, **props) -> rx.Component:
    return sortable_column_header(
        label,
        column,
        State,
        **props,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                _header("Назва позиції", "title"),
                _header(
                    "Одиниць ТМЦ",
                    "units_count",
                    width="1%",
                    white_space="nowrap",
                ),
                _header(
                    "Кількість",
                    "total_count",
                    width="1%",
                    white_space="nowrap",
                ),
                _header(
                    "Од. виміру",
                    "unit",
                    width="1%",
                    white_space="nowrap",
                ),
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(
            rx.foreach(
                State.rows,
                lambda row: rx.table.row(
                    rx.table.cell(row[1]),
                    rx.table.cell(row[2], width="1%", white_space="nowrap"),
                    rx.table.cell(row[3], width="1%", white_space="nowrap"),
                    rx.table.cell(row[4], width="1%", white_space="nowrap"),
                    on_click=State.open_storages(row[0], row[1]),
                    cursor="pointer",
                    _hover={"background_color": rx.color("accent", 3)},
                ),
            ),
        ),
        variant="surface",
        width="100%",
    )


def page_content() -> rx.Component:
    return rx.vstack(
        _filter_card(),
        rx.cond(
            State.table_loading,
            rx.skeleton(
                rx.box(width="100%", height="16em"),
                loading=True,
                width="100%",
            ),
            rx.cond(
                State.has_rows,
                _table(),
                rx.center(
                    rx.text("ТМЦ не знайдено", color="gray"),
                    width="100%",
                    padding="2em",
                ),
            ),
        ),
        spacing="4",
        width="100%",
    )


@require_login
def page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Звіти/Наявність ТМЦ на дату",
            rx.button(
                rx.icon("download", size=16),
                "Експорт у .csv",
                variant="outline",
                size="2",
                on_click=State.open_export_dialog,
            ),
            width="100%",
        ),
        rx.fragment(
            rx.skeleton(page_content(), loading=State.in_progress, height="100%"),
            _export_settings_dialog(),
            _storages_dialog(),
            _units_dialog(),
        ),
        on_mount=State.on_load,
    )
