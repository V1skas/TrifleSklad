import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import (
    CatalogMovementRow,
    CatalogProductRow,
    CatalogUnitRow,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.states.catalog_inspector_mixin import resize_catalog_table_event
from TrifleSklad.states.catalog_sidebar import CatalogSidebarState
from TrifleSklad.states.product import (
    ALL,
    AddProductsState,
    EditProductsState,
    ListProductsState,
    ViewProductsState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper, titled_section

_PRODUCT_CHIPS = [
    ("all", "Усі"),
    ("in_stock", "В наявності"),
    ("zero", "Нульовий залишок"),
    ("uniq", "З серійним номером"),
    ("divisible", "Подільні"),
    ("excluded", "Є поза обліком"),
]

_QUICK_UNITS = ("шт", "бух", "уп", "компл", "м", "кг", "л")
_QUICK_CAPACITY_UNITS = ("м", "шт", "л", "кг", "см")


def _params_cell(item: CatalogProductRow) -> rx.Component:
    return catalog_ui.product_params_badges(
        item.uniq,
        item.divisible,
        item.no_fixed_capacity,
        item.capacity_label,
        item.capacity_unit,
        item.has_excluded,
    )


def _product_table_row(item: CatalogProductRow) -> rx.Component:
    is_selected = ListProductsState.is_drawer_open & (ListProductsState.selected_id == item.id)
    return rx.table.row(
        rx.table.row_header_cell(
            catalog_ui.truncated_text(
                item.title,
                max_width="22rem",
                weight="medium",
                tooltip_text=item.description,
            ),
            align="left",
        ),
        rx.table.cell(
            catalog_ui.truncated_text(item.category_title, max_width="14rem"),
        ),
        rx.table.cell(_params_cell(item)),
        rx.table.cell(
            rx.hstack(
                rx.text(
                    item.total_stock_label,
                    size="2",
                    weight="medium",
                    color=rx.cond(
                        item.total_stock > 0,
                        rx.color("grass", 11),
                        rx.color("gray", 9),
                    ),
                ),
                rx.text(f"({item.units_count_label} {item.whole_unit_label})", size="1", color="gray"),
                spacing="1",
                align="center",
            ),
            white_space="nowrap",
        ),
        rx.cond(
            ~ListProductsState.is_drawer_open,
            rx.table.cell(rx.badge(item.storages_count.to_string(), variant="soft", size="1")),
        ),
        rx.table.cell(
            rx.hstack(
                rx.cond(
                    ListProductsState.get_user_actions.contains(Action.PRODUCTS_VIEW),
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("external-link", size=14),
                            variant="ghost",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                ListProductsState.open_view_360(item.id),
                            ],
                        ),
                        content="Картка 360°",
                    ),
                ),
                spacing="1",
                justify="end",
            ),
            width="1%",
            white_space="nowrap",
        ),
        align="center",
        height=catalog_ui.LIST_ROW_HEIGHT,
        background_color=rx.cond(is_selected, catalog_ui.SELECTED_ROW_BG, "transparent"),
        on_click=ListProductsState.open_row_drawer(item.id),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _products_table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("Назва", "title", ListProductsState, align="left"),
                sortable_column_header("Категорія", "category", ListProductsState),
                rx.table.column_header_cell("Параметри", color=rx.color("accent", 2)),
                sortable_column_header("Залишок", "total_stock", ListProductsState),
                rx.cond(
                    ~ListProductsState.is_drawer_open,
                    sortable_column_header("Об'єктів", "storages_count", ListProductsState),
                ),
                rx.table.column_header_cell("", width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListProductsState.items, _product_table_row)),
        variant="surface",
        width="100%",
    )


def _unit_mode_row(row: CatalogUnitRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(
            catalog_ui.truncated_text(row.catalog_title, max_width="18rem", weight="medium"),
        ),
        rx.table.cell(
            rx.hstack(
                rx.text(row.serial_number, size="2"),
                rx.cond(
                    row.has_serial,
                    rx.icon_button(
                        rx.icon("copy", size=12),
                        variant="ghost",
                        color_scheme="gray",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            rx.set_clipboard(row.serial_number),
                            rx.toast.info("Серійний номер скопійовано"),
                        ],
                    ),
                ),
                spacing="1",
                align="center",
            ),
            white_space="nowrap",
        ),
        rx.table.cell(rx.text(row.remain_label, size="2"), white_space="nowrap"),
        rx.table.cell(catalog_ui.truncated_text(row.storage_title, max_width="14rem")),
        rx.table.cell(catalog_ui.truncated_text(row.owner_title, max_width="12rem")),
        rx.table.cell(
            rx.cond(
                row.excluded_from_accounting,
                catalog_ui.status_badge("warning", "eye-off", "Поза обліком"),
                catalog_ui.status_badge("positive", "check", "В обліку"),
            ),
            width="1%",
            white_space="nowrap",
        ),
        align="center",
        height=catalog_ui.LIST_ROW_HEIGHT,
        on_click=rx.cond(
            ListProductsState.can_view_units_report,
            ListProductsState.open_unit_view(row.id),
            ListProductsState.open_view_360(row.catalog_id),
        ),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _units_mode_table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("ID", "id", ListProductsState, width="1%", white_space="nowrap"),
                sortable_column_header("Позиція", "title", ListProductsState),
                sortable_column_header("Серійний номер", "serial_number", ListProductsState),
                sortable_column_header("Залишок", "count", ListProductsState),
                sortable_column_header("Об'єкт", "storage", ListProductsState),
                sortable_column_header("Власник", "owner", ListProductsState),
                sortable_column_header("Облік", "excluded", ListProductsState),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListProductsState.unit_items, _unit_mode_row)),
        variant="surface",
        width="100%",
    )


def _drawer_unit_row(row: UnitDetailRow) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.text(
                    rx.cond(row.serial_number != "", f"SN: {row.serial_number}", f"ID #{row.id}"),
                    size="2",
                    weight="bold",
                ),
                rx.cond(
                    row.serial_number != "",
                    rx.icon_button(
                        rx.icon("copy", size=12),
                        variant="ghost",
                        color_scheme="gray",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            rx.set_clipboard(row.serial_number),
                            rx.toast.info("Серійний номер скопійовано"),
                        ],
                    ),
                ),
                rx.spacer(),
                rx.badge(row.remain_label, variant="soft", color_scheme="blue", size="1"),
                align="center",
                width="100%",
            ),
            rx.hstack(
                rx.text(f"{row.storage_title} • {row.owner_title}", size="1", color="gray"),
                rx.spacer(),
                rx.cond(
                    row.excluded_from_accounting,
                    catalog_ui.status_badge("warning", "eye-off", "Поза обліком"),
                ),
                align="center",
                width="100%",
            ),
            spacing="1",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        size="1",
        width="100%",
        cursor=rx.cond(ListProductsState.can_view_units_report, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=rx.cond(
            ListProductsState.can_view_units_report,
            ListProductsState.open_unit_view(row.id),
            rx.noop(),
        ),
    )


def _drawer_breakdown_row(row: StorageBreakdownRow) -> rx.Component:
    can_open = rx.cond(
        row.storage_type == StorageType.CLIENT,
        ListProductsState.can_view_clients,
        ListProductsState.can_view_storages,
    )
    return rx.table.row(
        rx.table.cell(
            rx.vstack(
                rx.text(row.storage_title, weight="medium", size="2"),
                rx.text(f"{row.storage_type_label} • {row.owner_title}", size="1", color="gray"),
                spacing="0",
                align="start",
            )
        ),
        rx.table.cell(
            rx.vstack(
                rx.text(row.total_count_label, weight="medium", size="2"),
                rx.text(row.units_label, size="1", color="gray"),
                spacing="0",
                align="end",
            ),
            align="right",
            white_space="nowrap",
        ),
        align="center",
        cursor=rx.cond(can_open, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListProductsState.open_breakdown_from_drawer(row.storage_type, row.storage_id),
    )


def _drawer_movement_row(row: CatalogMovementRow) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.badge(row.type_label, variant="soft", color_scheme="blue", size="1"),
                rx.text(f"#{row.id} • {row.date}", size="1", color="gray"),
                rx.spacer(),
                rx.badge(row.status_label, variant="soft", color_scheme="gray", size="1"),
                align="center",
                width="100%",
            ),
            rx.text(row.route, size="2", weight="medium", color=rx.color("gray", 12)),
            rx.text(f"Кількість: {row.qty_label}", size="1", color="gray"),
            spacing="1",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        size="1",
        width="100%",
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListProductsState.open_movement_from_drawer(row.url),
    )


def _product_drawer() -> rx.Component:
    header_actions = rx.hstack(
        rx.cond(
            ListProductsState.get_user_actions.contains(Action.PRODUCTS_VIEW),
            rx.button(
                rx.icon("maximize-2", size=13),
                "Картка 360°",
                variant="soft",
                size="1",
                type="button",
                on_click=ListProductsState.open_view_360(ListProductsState.selected_id),
            ),
        ),
        rx.cond(
            ListProductsState.get_user_actions.contains(Action.PRODUCTS_EDIT),
            rx.button(
                rx.icon("pencil", size=13),
                "Редагувати",
                variant="soft",
                size="1",
                type="button",
                on_click=ListProductsState.open_edit_form(ListProductsState.selected_id),
            ),
        ),
        rx.cond(
            ListProductsState.get_user_actions.contains(Action.PRODUCTS_DELETE),
            rx.icon_button(
                rx.icon("trash-2", size=13),
                variant="soft",
                color_scheme="red",
                size="1",
                type="button",
                on_click=ListProductsState.request_delete_selected,
            ),
        ),
        wrap="wrap",
        spacing="2",
        width="100%",
    )

    units_tab = rx.vstack(
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ListProductsState.drawer_units_search,
            on_change=ListProductsState.set_drawer_units_search,
            placeholder="Пошук за SN, об'єктом…",
            width="100%",
        ),
        rx.select.root(
            rx.select.trigger(placeholder="Усі об'єкти", width="100%"),
            rx.select.content(
                rx.select.item("Усі об'єкти", value=ALL),
                rx.foreach(
                    ListProductsState.drawer_storage_options,
                    lambda opt: rx.select.item(opt[0], value=opt[1]),
                ),
                width="100%",
            ),
            value=ListProductsState.drawer_units_storage_id,
            on_change=ListProductsState.set_drawer_units_storage_id,
        ),
        rx.cond(
            ListProductsState.drawer_units.length() > 0,
            rx.vstack(
                rx.foreach(ListProductsState.drawer_units, _drawer_unit_row),
                catalog_ui.load_more_button(
                    ListProductsState.drawer_units_has_more,
                    ListProductsState.load_more_drawer_units,
                ),
                spacing="2",
                width="100%",
                align="stretch",
            ),
            catalog_ui.empty_state(
                "Одиниці відсутні",
                "Не знайдено активних одиниць за поточними умовами.",
                icon_name="package-open",
            ),
        ),
        spacing="2",
        width="100%",
        align="stretch",
    )

    summary_tab = rx.vstack(
        rx.data_list.root(
            catalog_ui.data_row("Загальний залишок", ListProductsState.drawer_total_stock_label),
            catalog_ui.data_row("Одиниць", ListProductsState.drawer_units_count_label),
            catalog_ui.data_row("Об'єктів", ListProductsState.drawer_storages_count.to_string()),
            catalog_ui.data_row("Місткість", ListProductsState.drawer_capacity_label),
            catalog_ui.data_row("Опис", ListProductsState.drawer_description),
            width="100%",
        ),
        rx.separator(size="4"),
        rx.text("Розподіл за об'єктами", size="2", weight="bold"),
        rx.cond(
            ListProductsState.drawer_breakdown.length() > 0,
            rx.table.root(
                rx.table.body(
                    rx.foreach(ListProductsState.drawer_breakdown, _drawer_breakdown_row)
                ),
                variant="surface",
                size="1",
                width="100%",
            ),
            rx.text("На балансі об'єктів немає активних залишків.", size="2", color="gray"),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    movements_tab = rx.cond(
        ListProductsState.drawer_movements.length() > 0,
        rx.vstack(
            rx.foreach(ListProductsState.drawer_movements, _drawer_movement_row),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        catalog_ui.empty_state(
            "Рухів не знайдено",
            "За цією позицією ще не оформлювались документи руху.",
            icon_name="arrow-left-right",
        ),
    )

    tabs_root = rx.tabs.root(
        rx.tabs.list(
            rx.tabs.trigger("Одиниці", value="units"),
            rx.tabs.trigger("Зведення", value="summary"),
            rx.tabs.trigger("Рухи", value="movements"),
            rx.cond(
                ListProductsState.get_user_actions.contains(Action.PRODUCTS_HISTORY),
                rx.tabs.trigger("Історія", value="history"),
            ),
            margin_bottom="0.75rem",
        ),
        rx.tabs.content(units_tab, value="units"),
        rx.tabs.content(summary_tab, value="summary"),
        rx.tabs.content(movements_tab, value="movements"),
        rx.tabs.content(history_block(ListProductsState), value="history"),
        value=ListProductsState.active_drawer_tab,
        on_change=ListProductsState.set_drawer_tab,
        width="100%",
    )

    return catalog_ui.inspector_drawer(
        eyebrow="Позиція каталогу",
        title=ListProductsState.drawer_title,
        subtitle=ListProductsState.drawer_subtitle,
        header_actions=header_actions,
        tabs_root=tabs_root,
        on_close=ListProductsState.close_drawer,
        loading=ListProductsState.drawer_loading,
    )


def _breadcrumbs_bar() -> rx.Component:
    return rx.cond(
        ListProductsState.has_breadcrumbs,
        rx.card(
            rx.flex(
                rx.icon("folder-tree", size=15, color=rx.color("accent", 10)),
                rx.button(
                    "Усі категорії",
                    variant="ghost",
                    size="1",
                    type="button",
                    on_click=ListProductsState.select_breadcrumb(ALL),
                ),
                rx.foreach(
                    ListProductsState.breadcrumbs,
                    lambda b: rx.hstack(
                        rx.icon("chevron-right", size=13, color=rx.color("gray", 9)),
                        rx.button(
                            b[1],
                            variant="ghost",
                            size="1",
                            type="button",
                            on_click=ListProductsState.select_breadcrumb(b[0]),
                        ),
                        spacing="1",
                        align="center",
                    ),
                ),
                rx.spacer(),
                rx.cond(
                    CatalogSidebarState.can_manage_categories,
                    rx.button(
                        rx.icon("sliders-horizontal", size=13),
                        "Налаштувати категорію",
                        variant="soft",
                        size="1",
                        type="button",
                        on_click=CatalogSidebarState.open_edit_category(
                            ListProductsState.active_category_int
                        ),
                    ),
                ),
                wrap="wrap",
                spacing="2",
                align="center",
                width="100%",
            ),
            variant="surface",
            size="1",
            width="100%",
        ),
    )


def list_page_content() -> rx.Component:
    mode_switch = catalog_ui.balance_mode_switch(
        ListProductsState.view_mode,
        ListProductsState.set_view_mode,
    )

    main_table_block = catalog_ui.paginated_table_shell(
        rx.cond(
            ListProductsState.has_items,
            rx.cond(
                ListProductsState.is_units_mode,
                _units_mode_table(),
                _products_table(),
            ),
            catalog_ui.empty_state(
                "Записів не знайдено",
                "Спробуйте змінити пошуковий запит, фільтр-чіп або обрати іншу категорію.",
                icon_name="package-search",
                action_label="Скинути фільтри",
                on_action=ListProductsState.reset_all_filters,
            ),
        ),
        pagination(ListProductsState),
        resize_catalog_table_event(ListProductsState.apply_viewport_page_size),
    )

    return rx.vstack(
        rx.box(_breadcrumbs_bar(), flex_shrink="0", width="100%"),
        rx.box(
            catalog_ui.search_and_chips_bar(
                search_value=ListProductsState.search_str,
                on_search=ListProductsState.set_search_str,
                placeholder="Пошук за назвою, описом, серійним номером або об'єктом…",
                chips=_PRODUCT_CHIPS,
                active_chip=ListProductsState.chip_filter,
                on_chip=ListProductsState.set_chip_filter,
                show_reset=ListProductsState.has_active_filters,
                on_reset=ListProductsState.reset_all_filters,
                right_slot=mode_switch,
            ),
            flex_shrink="0",
            width="100%",
        ),
        catalog_ui.split_workspace(
            main_table_block,
            _product_drawer(),
            ListProductsState.is_drawer_open & (~ListProductsState.is_units_mode),
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ListProductsState.delete_dialog_open,
            on_open_change=ListProductsState.set_delete_dialog_open,
            title="Видалення позиції каталогу",
            item_name=ListProductsState.delete_target_title,
            can_delete=ListProductsState.delete_allowed,
            blocked_reason=ListProductsState.delete_blocked_reason,
            on_confirm=ListProductsState.confirm_delete,
        ),
        spacing="3",
        width="100%",
        height="100%",
        min_height="0",
        align="stretch",
        overflow="hidden",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Каталог ТМЦ",
            rx.cond(
                ListProductsState.get_user_actions.contains(Action.PRODUCTS_CREATE),
                controls.button_primary("Створити", on_click=ListProductsState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListProductsState.in_progress, height="100%"),
        on_mount=ListProductsState.on_load,
        scroll=False,
    )


def _create_category_dialog(state) -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Створення категорії"),
            rx.vstack(
                rx.text("*Назва:", size="2"),
                controls.input_field(
                    value=state.new_category_title,
                    on_change=state.set_new_category_title,
                    width="100%",
                ),
                rx.text("Опис:", size="2"),
                controls.text_area_field(
                    value=state.new_category_description,
                    on_change=state.set_new_category_description,
                    width="100%",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Скасувати",
                        on_click=state.set_create_category_open(False),
                    ),
                    controls.dialog_confirm_button("Створити", on_click=state.create_category),
                ),
                spacing="2",
                width="100%",
            ),
            width="28em",
        ),
        open=state.is_create_category_open,
        on_open_change=state.set_create_category_open,
    )


def _category_select_row(state) -> rx.Component:
    return rx.vstack(
        rx.select.root(
            rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
            rx.select.content(
                rx.foreach(state.list_categories, lambda c: rx.select.item(c[1], value=c[0])),
                width="100%",
            ),
            value=state.category_id,
            on_change=state.set_category_id,
            width="100%",
        ),
        rx.hstack(
            rx.spacer(),
            rx.cond(
                state.get_user_actions.contains(Action.CATEGORIES_CREATE),
                rx.button(
                    rx.icon("plus", size=14),
                    "Створити категорію",
                    variant="ghost",
                    size="2",
                    type="button",
                    on_click=state.open_create_category,
                ),
            ),
            width="100%",
        ),
        _create_category_dialog(state),
        spacing="1",
        width="100%",
    )


def _units_datalist(state) -> rx.Component:
    return rx.el.datalist(
        rx.foreach(state.all_units_cache, lambda unit: rx.el.option(value=unit)),
        id="units-datalist",
    )


def _form_fields(state, uniq_disabled: bool) -> rx.Component:
    return rx.grid(
        titled_section(
            "Основна інформація",
            rx.text("*Назва", weight="medium", size="2"),
            controls.input_field(value=state.title, on_change=state.set_title, width="100%"),
            rx.text("*Категорія", weight="medium", size="2"),
            _category_select_row(state),
            rx.text("Одиниця виміру", weight="medium", size="2"),
            controls.input_field(
                list="units-datalist",
                value=state.unit,
                on_change=state.set_unit,
                placeholder="Наприклад: шт, м, уп…",
                width="100%",
            ),
            rx.flex(
                *[
                    rx.button(
                        u,
                        variant=rx.cond(state.unit == u, "solid", "soft"),
                        color_scheme=rx.cond(state.unit == u, "blue", "gray"),
                        size="1",
                        radius="full",
                        type="button",
                        on_click=state.set_unit(u),
                    )
                    for u in _QUICK_UNITS
                ],
                wrap="wrap",
                spacing="1",
                width="100%",
            ),
            _units_datalist(state),
            rx.text("Опис", weight="medium", size="2"),
            controls.text_area_field(
                value=state.description,
                on_change=state.set_description,
                width="100%",
            ),
        ),
        titled_section(
            "Параметри обліку",
            rx.text("Місткість", weight="medium", size="2"),
            controls.input_field(
                type="number",
                min="0",
                step="any",
                value=state.capacity_input,
                on_change=state.set_capacity,
                width="100%",
                disabled=state.uniq | state.no_fixed_capacity,
            ),
            rx.text(
                rx.cond(state.divisible, "*Одиниця виміру ємності", "Одиниця виміру ємності"),
                weight="medium",
                size="2",
            ),
            controls.input_field(
                list="units-datalist",
                value=state.capacity_unit,
                on_change=state.set_capacity_unit,
                placeholder="Наприклад: м, шт, л, кг…",
                width="100%",
                disabled=state.uniq | ~state.divisible,
            ),
            rx.flex(
                *[
                    rx.button(
                        u,
                        variant=rx.cond(state.capacity_unit == u, "solid", "soft"),
                        color_scheme=rx.cond(state.capacity_unit == u, "blue", "gray"),
                        size="1",
                        radius="full",
                        type="button",
                        disabled=state.uniq | ~state.divisible,
                        on_click=state.set_capacity_unit(u),
                    )
                    for u in _QUICK_CAPACITY_UNITS
                ],
                wrap="wrap",
                spacing="1",
                width="100%",
            ),
            rx.checkbox(
                "Має серійний номер",
                checked=state.uniq,
                on_change=state.set_uniq,
                size="3",
                disabled=uniq_disabled,
            ),
            rx.checkbox(
                "Подільний",
                checked=state.divisible,
                on_change=state.set_divisible,
                size="3",
                disabled=uniq_disabled or state.uniq,
            ),
            rx.checkbox(
                "Без фіксованої ємності",
                checked=state.no_fixed_capacity,
                on_change=state.set_no_fixed_capacity,
                size="3",
                disabled=state.uniq | ~state.divisible,
            ),
            rx.callout.root(
                rx.callout.icon(rx.icon("info")),
                rx.callout.text(
                    "Ознаки «Серійний номер» та «Подільний» фіксуються після створення, оскільки за ними формуються облікові одиниці на складах."
                ),
                color_scheme="blue",
                variant="soft",
            ),
        ),
        columns=rx.breakpoints(initial="1", md="2"),
        spacing="4",
        align_items="stretch",
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Каталог ТМЦ/Додавання",
            controls.button_primary("Зберегти", on_click=AddProductsState.on_save),
            left=controls.button_back(routes.CATALOG_PRODUCTS, label="Скасувати"),
            width="100%",
        ),
        _form_fields(AddProductsState, uniq_disabled=False),
        on_mount=AddProductsState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Каталог ТМЦ/Редагування",
            controls.button_primary("Зберегти", on_click=EditProductsState.on_save),
            left=controls.button_back(routes.CATALOG_PRODUCTS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(
            _form_fields(EditProductsState, uniq_disabled=True),
            loading=EditProductsState.in_process,
            height="100%",
        ),
    )


def _view_breakdown_row(row: StorageBreakdownRow) -> rx.Component:
    can_open = rx.cond(
        row.storage_type == StorageType.CLIENT,
        ViewProductsState.can_view_clients,
        ViewProductsState.can_view_storages,
    )
    return rx.table.row(
        rx.table.row_header_cell(
            rx.text(row.storage_title, weight="medium"),
            align="left",
        ),
        rx.table.cell(row.storage_type_label),
        rx.table.cell(row.owner_title),
        rx.table.cell(rx.text(row.total_count_label, weight="medium")),
        rx.table.cell(row.units_label),
        rx.table.cell(
            rx.cond(
                row.excluded_count > 0,
                catalog_ui.status_badge(
                    "warning",
                    "eye-off",
                    f"{row.excluded_count} поза обліком",
                ),
                rx.text("—", color="gray"),
            )
        ),
        align="center",
        cursor=rx.cond(can_open, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewProductsState.open_breakdown_row(row.storage_type, row.storage_id),
    )


def _view_unit_row(row: UnitDetailRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(
            rx.cond(
                row.serial_number != "",
                rx.hstack(
                    rx.text(row.serial_number),
                    rx.icon_button(
                        rx.icon("copy", size=12),
                        variant="ghost",
                        color_scheme="gray",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            rx.set_clipboard(row.serial_number),
                            rx.toast.info("Серійний номер скопійовано"),
                        ],
                    ),
                    spacing="1",
                    align="center",
                ),
                rx.text("—", color="gray"),
            )
        ),
        rx.table.cell(row.remain_label),
        rx.table.cell(row.storage_title),
        rx.table.cell(row.owner_title),
        rx.table.cell(
            rx.cond(
                row.excluded_from_accounting,
                catalog_ui.status_badge("warning", "eye-off", "Поза обліком"),
                catalog_ui.status_badge("positive", "check", "В обліку"),
            )
        ),
        align="center",
        cursor=rx.cond(ViewProductsState.can_view_units_report, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewProductsState.open_unit_row(row.id),
    )


def _view_movement_row(row: CatalogMovementRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(rx.badge(row.type_label, variant="soft", color_scheme="blue", size="1")),
        rx.table.cell(row.date, white_space="nowrap"),
        rx.table.cell(row.route),
        rx.table.cell(row.qty_label),
        rx.table.cell(row.status_label),
        align="center",
        on_click=rx.redirect(row.url),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def view_page_content() -> rx.Component:
    stat_strip = catalog_ui.summary_stat_strip(
        catalog_ui.stat_card("Загальна кількість", ViewProductsState.stat_total_label, icon_name="boxes"),
        catalog_ui.stat_card("Залишок на складах", ViewProductsState.stat_warehouse_label, icon_name="warehouse"),
        catalog_ui.stat_card(
            "На площадках та у відділах",
            ViewProductsState.stat_sites_label,
            icon_name="radio-tower",
        ),
        catalog_ui.stat_card(
            "Встановлено у клієнтів",
            ViewProductsState.stat_clients_label,
            icon_name="users",
            color_scheme="grass",
        ),
        catalog_ui.stat_card(
            "Поза бухобліком",
            ViewProductsState.stat_excluded_label,
            icon_name="eye-off",
            color_scheme="amber",
        ),
    )

    stocks_tab = rx.vstack(
        catalog_ui.storage_types_filter_bar(ViewProductsState),
        rx.cond(
            ViewProductsState.breakdown_rows.length() > 0,
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Об'єкт", "stocks", "storage_title", ViewProductsState, align="left"),
                        catalog_ui.table_sortable_header("Тип", "stocks", "storage_type", ViewProductsState),
                        catalog_ui.table_sortable_header("Власник", "stocks", "owner_title", ViewProductsState),
                        catalog_ui.table_sortable_header("Залишок", "stocks", "total_count", ViewProductsState),
                        catalog_ui.table_sortable_header("Одиниць", "stocks", "units_count", ViewProductsState),
                        catalog_ui.table_sortable_header("Бухоблік", "stocks", "excluded_count", ViewProductsState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewProductsState.breakdown_rows, _view_breakdown_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Залишки відсутні",
                "За обраними типами місць зберігання немає активних одиниць цієї позиції.",
                icon_name="package-open",
            ),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    units_tab = rx.vstack(
        catalog_ui.storage_types_filter_bar(ViewProductsState),
        rx.flex(
            rx.box(
                controls.search_field(
                    rx.input.slot(rx.icon("search", size=14)),
                    value=ViewProductsState.units_search,
                    on_change=ViewProductsState.set_units_search,
                    placeholder="Пошук за серійним номером, об'єктом, власником…",
                    width="100%",
                ),
                flex="1",
                min_width="14rem",
            ),
            rx.select.root(
                rx.select.trigger(placeholder="Усі об'єкти", width="16rem"),
                rx.select.content(
                    rx.select.item("Усі об'єкти", value=ALL),
                    rx.foreach(
                        ViewProductsState.storage_options,
                        lambda opt: rx.select.item(opt[0], value=opt[1]),
                    ),
                    width="100%",
                ),
                value=ViewProductsState.units_storage_id,
                on_change=ViewProductsState.set_units_storage_id,
            ),
            direction=rx.breakpoints(initial="column", sm="row"),
            spacing="3",
            width="100%",
        ),
        rx.cond(
            ViewProductsState.unit_rows.length() > 0,
            rx.vstack(
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            catalog_ui.table_sortable_header("ID", "units", "id", ViewProductsState, width="1%"),
                            catalog_ui.table_sortable_header("Серійний номер", "units", "serial_number", ViewProductsState),
                            catalog_ui.table_sortable_header("Залишок", "units", "count", ViewProductsState),
                            catalog_ui.table_sortable_header("Об'єкт", "units", "storage", ViewProductsState),
                            catalog_ui.table_sortable_header("Власник", "units", "owner", ViewProductsState),
                            catalog_ui.table_sortable_header("Облік", "units", "excluded", ViewProductsState),
                            align="center",
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(rx.foreach(ViewProductsState.unit_rows, _view_unit_row)),
                    variant="surface",
                    width="100%",
                ),
                catalog_ui.load_more_button(
                    ViewProductsState.units_has_more,
                    ViewProductsState.load_more_units,
                ),
                spacing="2",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Одиниці відсутні",
                "Не знайдено жодної одиниці за обраними фільтрами.",
                icon_name="package-open",
            ),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    movements_tab = rx.vstack(
        catalog_ui.movement_types_filter_bar(ViewProductsState),
        rx.cond(
            ViewProductsState.movement_rows.length() > 0,
            rx.vstack(
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            catalog_ui.table_sortable_header("№", "movements", "id", ViewProductsState, width="1%"),
                            catalog_ui.table_sortable_header("Тип", "movements", "type", ViewProductsState),
                            catalog_ui.table_sortable_header("Дата", "movements", "date", ViewProductsState),
                            catalog_ui.table_sortable_header("Маршрут", "movements", "route", ViewProductsState),
                            catalog_ui.table_sortable_header("Позицій", "movements", "qty", ViewProductsState),
                            catalog_ui.table_sortable_header("Статус", "movements", "status", ViewProductsState),
                            align="center",
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(rx.foreach(ViewProductsState.movement_rows, _view_movement_row)),
                    variant="surface",
                    width="100%",
                ),
                catalog_ui.load_more_button(
                    ViewProductsState.movements_has_more,
                    ViewProductsState.load_more_movements,
                ),
                spacing="2",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Рухи відсутні",
                "За обраними параметрами не знайдено жодного руху.",
                icon_name="arrow-left-right",
            ),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    main_tab = rx.grid(
        titled_section(
            "Основна інформація",
            rx.data_list.root(
                catalog_ui.data_row("Назва", ViewProductsState.title),
                catalog_ui.data_row("Категорія", ViewProductsState.category_breadcrumb_text),
                catalog_ui.data_row("Одиниця виміру", ViewProductsState.unit),
                catalog_ui.data_row("Опис", ViewProductsState.description),
                width="100%",
            ),
        ),
        titled_section(
            "Параметри обліку",
            rx.data_list.root(
                catalog_ui.data_row(
                    "Має серійний номер",
                    rx.cond(
                        ViewProductsState.uniq,
                        catalog_ui.status_badge("accent", "hash", "Так"),
                        catalog_ui.status_badge("neutral", "minus", "Ні"),
                    ),
                ),
                catalog_ui.data_row(
                    "Подільний",
                    rx.cond(
                        ViewProductsState.divisible,
                        catalog_ui.status_badge("positive", "scissors", "Так"),
                        catalog_ui.status_badge("neutral", "minus", "Ні"),
                    ),
                ),
                rx.cond(
                    ViewProductsState.divisible,
                    catalog_ui.data_row(
                        "Місткість",
                        rx.cond(
                            ViewProductsState.no_fixed_capacity,
                            "∞",
                            ViewProductsState.capacity,
                        ),
                    ),
                ),
                rx.cond(
                    ViewProductsState.divisible,
                    catalog_ui.data_row(
                        "Одиниця виміру ємності",
                        rx.cond(
                            ViewProductsState.capacity_unit != "",
                            ViewProductsState.capacity_unit,
                            "—",
                        ),
                    ),
                ),
                rx.cond(
                    ViewProductsState.divisible,
                    catalog_ui.data_row(
                        "Без фіксованої ємності",
                        rx.cond(ViewProductsState.no_fixed_capacity, "Так", "Ні"),
                    ),
                ),
                width="100%",
            ),
        ),
        columns=rx.breakpoints(initial="1", md="2"),
        spacing="4",
        width="100%",
    )

    hero_card = rx.card(
        rx.vstack(
            rx.text(ViewProductsState.category_breadcrumb_text, size="2", color="gray"),
            rx.heading(ViewProductsState.title, size="6", weight="bold"),
            spacing="1",
            align="start",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )

    tabs_list = rx.tabs.list(
        rx.tabs.trigger("Залишки", value="stocks"),
        rx.tabs.trigger("Одиниці та SN", value="units"),
        rx.tabs.trigger("Рухи", value="movements"),
        rx.tabs.trigger("Основне", value="main"),
        rx.cond(
            ViewProductsState.get_user_actions.contains(Action.PRODUCTS_HISTORY),
            rx.tabs.trigger("Історія змін", value="history"),
        ),
        margin_bottom="0.75rem",
    )

    delete_dialog = catalog_ui.safe_delete_dialog(
        is_open=ViewProductsState.delete_dialog_open,
        on_open_change=ViewProductsState.set_delete_dialog_open,
        title="Видалення позиції каталогу",
        item_name=ViewProductsState.title,
        can_delete=ViewProductsState.delete_allowed,
        blocked_reason=ViewProductsState.delete_blocked_reason,
        on_confirm=ViewProductsState.on_click_delete,
    )

    return catalog_ui.view_360_shell(
        hero_card=hero_card,
        stat_strip=stat_strip,
        tabs_list=tabs_list,
        tab_panels=(
            catalog_ui.tab_scroll_panel(stocks_tab, value="stocks"),
            catalog_ui.tab_scroll_panel(units_tab, value="units"),
            catalog_ui.tab_scroll_panel(movements_tab, value="movements"),
            catalog_ui.tab_scroll_panel(main_tab, value="main"),
            catalog_ui.tab_scroll_panel(history_block(ViewProductsState), value="history"),
        ),
        active_tab=ViewProductsState.active_tab,
        on_tab_change=ViewProductsState.set_active_tab,
        delete_dialog=delete_dialog,
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Каталог ТМЦ/Перегляд",
            rx.cond(
                ViewProductsState.get_user_actions.contains(Action.PRODUCTS_DELETE),
                controls.button_secondary(
                    "Видалити",
                    color_scheme="red",
                    on_click=ViewProductsState.open_delete_dialog,
                ),
            ),
            rx.cond(
                ViewProductsState.get_user_actions.contains(Action.PRODUCTS_EDIT),
                controls.button_primary("Редагувати", on_click=ViewProductsState.on_click_edit),
            ),
            left=controls.button_back(routes.CATALOG_PRODUCTS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewProductsState.in_process, height="100%"),
        scroll=False,
    )
