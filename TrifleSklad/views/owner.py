import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    OwnerRow,
    StorageBreakdownRow,
    UnitDetailRow,
)
from TrifleSklad.states.catalog_inspector_mixin import resize_catalog_table_event
from TrifleSklad.states.owner import (
    AddOwnerState,
    EditOwnerState,
    ListOwnerState,
    ViewOwnerState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper, titled_section

_OWNER_CHIPS = [
    ("all", "Усі"),
    ("default", "За замовчуванням"),
    ("with_stock", "З залишком"),
    ("excluded", "Є поза обліком"),
]


def _table_row(item: OwnerRow) -> rx.Component:
    is_selected = ListOwnerState.is_drawer_open & (ListOwnerState.selected_id == item.id)
    return rx.table.row(
        rx.table.row_header_cell(
            rx.hstack(
                catalog_ui.truncated_text(item.title, max_width="22rem", weight="medium"),
                rx.cond(
                    item.is_default,
                    catalog_ui.status_badge("accent", "star", "Основний"),
                ),
                spacing="2",
                align="center",
            ),
            align="left",
        ),
        rx.table.cell(rx.badge(item.catalog_positions_count.to_string(), variant="soft", size="1")),
        rx.table.cell(
            rx.badge(f"{item.units_count} од.", variant="soft", color_scheme="blue", size="1")
        ),
        rx.cond(
            ~ListOwnerState.is_drawer_open,
            rx.table.cell(rx.badge(item.storages_count.to_string(), variant="soft", size="1")),
        ),
        rx.table.cell(
            rx.cond(
                item.excluded_count > 0,
                catalog_ui.status_badge("warning", "eye-off", item.excluded_count.to_string()),
                rx.text("0", color="gray", size="2"),
            )
        ),
        rx.table.cell(
            rx.cond(
                ListOwnerState.get_user_actions.contains(Action.OWNERS_VIEW),
                rx.tooltip(
                    rx.icon_button(
                        rx.icon("external-link", size=14),
                        variant="ghost",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            ListOwnerState.open_view_360(item.id),
                        ],
                    ),
                    content="Картка 360°",
                ),
            ),
            width="1%",
            white_space="nowrap",
        ),
        align="center",
        height=catalog_ui.LIST_ROW_HEIGHT,
        background_color=rx.cond(is_selected, catalog_ui.SELECTED_ROW_BG, "transparent"),
        on_click=ListOwnerState.open_row_drawer(item.id),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("Власник", "title", ListOwnerState, align="left"),
                rx.table.column_header_cell("Позицій", color=rx.color("accent", 2)),
                sortable_column_header("Одиниць", "units_count", ListOwnerState),
                rx.cond(
                    ~ListOwnerState.is_drawer_open,
                    rx.table.column_header_cell("Об'єктів", color=rx.color("accent", 2)),
                ),
                rx.table.column_header_cell("Поза обліком", color=rx.color("accent", 2)),
                rx.table.column_header_cell("", width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListOwnerState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def _drawer_position_row(row: BalancePositionRow) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.text(row.title, size="2", weight="medium", flex="1", min_width="0"),
                rx.badge(
                    f"{row.total_stock_label} ({row.units_count_label} {row.whole_unit_label})",
                    variant="soft",
                    color_scheme="blue",
                    size="1",
                    flex_shrink="0",
                ),
                align="center",
                spacing="2",
                width="100%",
            ),
            rx.hstack(
                rx.text(f"{row.category_title} • об'єктів: {row.peers_count}", size="1", color="gray"),
                rx.spacer(),
                rx.cond(
                    row.has_excluded,
                    catalog_ui.status_badge("warning", "eye-off", f"{row.excluded_count} поза обліком"),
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
        cursor=rx.cond(ListOwnerState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListOwnerState.open_product_from_drawer(row.catalog_id),
    )


def _drawer_unit_row(row: UnitDetailRow) -> rx.Component:
    clickable = ListOwnerState.can_view_units_report | ListOwnerState.can_view_products
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.text(row.catalog_title, size="2", weight="medium", flex="1", min_width="0"),
                rx.badge(row.remain_label, variant="soft", color_scheme="blue", size="1", flex_shrink="0"),
                align="center",
                spacing="2",
                width="100%",
            ),
            rx.hstack(
                rx.text(
                    rx.cond(
                        row.serial_number != "",
                        f"SN: {row.serial_number} • {row.storage_title}",
                        f"ID #{row.id} • {row.storage_title}",
                    ),
                    size="1",
                    color="gray",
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
        cursor=rx.cond(clickable, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListOwnerState.open_unit_from_drawer(row.id, row.catalog_id),
    )


def _drawer_breakdown_row(row: StorageBreakdownRow) -> rx.Component:
    can_open = rx.cond(
        row.storage_type == StorageType.CLIENT,
        ListOwnerState.can_view_clients,
        ListOwnerState.can_view_storages,
    )
    return rx.table.row(
        rx.table.cell(
            rx.vstack(
                rx.text(row.storage_title, weight="medium", size="2"),
                rx.text(row.storage_type_label, size="1", color="gray"),
                spacing="0",
                align="start",
            )
        ),
        rx.table.cell(
            rx.badge(f"{row.units_count} од.", variant="soft", color_scheme="blue", size="1"),
            align="right",
            white_space="nowrap",
        ),
        align="center",
        cursor=rx.cond(can_open, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListOwnerState.open_breakdown_from_drawer(row.storage_type, row.storage_id),
    )


def _owner_drawer() -> rx.Component:
    header_actions = rx.hstack(
        rx.cond(
            ListOwnerState.get_user_actions.contains(Action.OWNERS_VIEW),
            rx.button(
                rx.icon("maximize-2", size=13),
                "Картка 360°",
                variant="soft",
                size="1",
                type="button",
                on_click=ListOwnerState.open_view_360(ListOwnerState.selected_id),
            ),
        ),
        rx.cond(
            ListOwnerState.get_user_actions.contains(Action.OWNERS_EDIT),
            rx.button(
                rx.icon("pencil", size=13),
                "Редагувати",
                variant="soft",
                size="1",
                type="button",
                on_click=ListOwnerState.open_edit_form(ListOwnerState.selected_id),
            ),
        ),
        rx.cond(
            ListOwnerState.get_user_actions.contains(Action.OWNERS_DELETE),
            rx.icon_button(
                rx.icon("trash-2", size=13),
                variant="soft",
                color_scheme="red",
                size="1",
                type="button",
                on_click=ListOwnerState.request_delete_selected,
            ),
        ),
        wrap="wrap",
        spacing="2",
        width="100%",
    )

    units_tab = rx.vstack(
        catalog_ui.balance_mode_switch(
            ListOwnerState.drawer_balance_mode,
            ListOwnerState.set_drawer_balance_mode,
        ),
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ListOwnerState.drawer_units_search,
            on_change=ListOwnerState.set_drawer_units_search,
            placeholder="Пошук за позицією, SN, об'єктом…",
            width="100%",
        ),
        rx.cond(
            ListOwnerState.is_drawer_positions_mode,
            rx.cond(
                ListOwnerState.drawer_positions.length() > 0,
                rx.vstack(
                    rx.foreach(ListOwnerState.drawer_positions, _drawer_position_row),
                    catalog_ui.load_more_button(
                        ListOwnerState.drawer_balance_has_more,
                        ListOwnerState.load_more_drawer_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "ТМЦ відсутні",
                    "На балансі цього власника немає активних позицій.",
                    icon_name="package-open",
                ),
            ),
            rx.cond(
                ListOwnerState.drawer_units.length() > 0,
                rx.vstack(
                    rx.foreach(ListOwnerState.drawer_units, _drawer_unit_row),
                    catalog_ui.load_more_button(
                        ListOwnerState.drawer_balance_has_more,
                        ListOwnerState.load_more_drawer_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "ТМЦ відсутні",
                    "На балансі цього власника немає активних одиниць.",
                    icon_name="package-open",
                ),
            ),
        ),
        spacing="2",
        width="100%",
        align="stretch",
    )

    summary_tab = rx.vstack(
        rx.data_list.root(
            catalog_ui.data_row("Позицій ТМЦ", ListOwnerState.drawer_positions_count.to_string()),
            catalog_ui.data_row("Одиниць", ListOwnerState.drawer_units_count.to_string()),
            catalog_ui.data_row("Об'єктів", ListOwnerState.drawer_storages_count.to_string()),
            catalog_ui.data_row("Поза обліком", ListOwnerState.drawer_excluded_count.to_string()),
            catalog_ui.data_row(
                "За замовчуванням",
                rx.cond(ListOwnerState.drawer_is_default, "Так", "Ні"),
            ),
            catalog_ui.data_row("Опис", ListOwnerState.drawer_description),
            width="100%",
        ),
        rx.separator(size="4"),
        rx.text("Розподіл за об'єктами", size="2", weight="bold"),
        rx.cond(
            ListOwnerState.drawer_breakdown.length() > 0,
            rx.table.root(
                rx.table.body(
                    rx.foreach(ListOwnerState.drawer_breakdown, _drawer_breakdown_row)
                ),
                variant="surface",
                size="1",
                width="100%",
            ),
            rx.text("Немає активних залишків на об'єктах.", size="2", color="gray"),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    tabs_root = rx.tabs.root(
        rx.tabs.list(
            rx.tabs.trigger("На балансі", value="units"),
            rx.tabs.trigger("Зведення", value="summary"),
            rx.cond(
                ListOwnerState.get_user_actions.contains(Action.OWNERS_HISTORY),
                rx.tabs.trigger("Історія", value="history"),
            ),
            margin_bottom="0.75rem",
        ),
        rx.tabs.content(units_tab, value="units"),
        rx.tabs.content(summary_tab, value="summary"),
        rx.tabs.content(history_block(ListOwnerState), value="history"),
        value=ListOwnerState.active_drawer_tab,
        on_change=ListOwnerState.set_drawer_tab,
        width="100%",
    )

    return catalog_ui.inspector_drawer(
        eyebrow="Власник ТМЦ",
        title=ListOwnerState.drawer_title,
        subtitle=ListOwnerState.drawer_subtitle,
        header_actions=header_actions,
        tabs_root=tabs_root,
        on_close=ListOwnerState.close_drawer,
        loading=ListOwnerState.drawer_loading,
    )


def list_page_content() -> rx.Component:
    main_block = catalog_ui.paginated_table_shell(
        rx.cond(
            ListOwnerState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Власників не знайдено",
                "Спробуйте змінити рядок пошуку або фільтр-чіп.",
                icon_name="user-round",
                action_label="Скинути фільтри",
                on_action=ListOwnerState.reset_all_filters,
            ),
        ),
        pagination(ListOwnerState),
        resize_catalog_table_event(ListOwnerState.apply_viewport_page_size),
    )

    return rx.vstack(
        rx.box(
            catalog_ui.search_and_chips_bar(
                search_value=ListOwnerState.search_str,
                on_search=ListOwnerState.set_search_str,
                placeholder="Пошук за назвою або описом…",
                chips=_OWNER_CHIPS,
                active_chip=ListOwnerState.chip_filter,
                on_chip=ListOwnerState.set_chip_filter,
                show_reset=ListOwnerState.has_active_filters,
                on_reset=ListOwnerState.reset_all_filters,
            ),
            flex_shrink="0",
            width="100%",
        ),
        catalog_ui.split_workspace(
            main_block,
            _owner_drawer(),
            ListOwnerState.is_drawer_open,
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ListOwnerState.delete_dialog_open,
            on_open_change=ListOwnerState.set_delete_dialog_open,
            title="Видалення власника",
            item_name=ListOwnerState.delete_target_title,
            can_delete=ListOwnerState.delete_allowed,
            blocked_reason=ListOwnerState.delete_blocked_reason,
            on_confirm=ListOwnerState.confirm_delete,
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
            "Власники ТМЦ",
            rx.cond(
                ListOwnerState.get_user_actions.contains(Action.OWNERS_CREATE),
                controls.button_primary("Створити", on_click=ListOwnerState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListOwnerState.in_progress, height="100%"),
        on_mount=ListOwnerState.on_load,
        scroll=False,
    )


def _form_fields(title, description, is_default, set_title, set_description, set_is_default) -> rx.Component:
    return titled_section(
        "Інформація",
        rx.text("*Назва", weight="medium", size="2"),
        controls.input_field(value=title, on_change=set_title, placeholder="Назва", width="100%"),
        rx.text("Опис", weight="medium", size="2"),
        controls.text_area_field(value=description, on_change=set_description, placeholder="Опис", width="100%"),
        rx.hstack(
            rx.switch(checked=is_default, on_change=set_is_default),
            rx.text("За замовчуванням для рухів", size="2"),
            align="center",
            spacing="2",
        ),
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Власники ТМЦ/Додавання",
            controls.button_primary("Зберегти", on_click=AddOwnerState.on_save),
            left=controls.button_back(routes.CATALOG_OWNERS, label="Скасувати"),
            width="100%",
        ),
        _form_fields(
            AddOwnerState.title,
            AddOwnerState.description,
            AddOwnerState.is_default,
            AddOwnerState.set_title,
            AddOwnerState.set_description,
            AddOwnerState.set_is_default,
        ),
        on_mount=AddOwnerState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Власники ТМЦ/Редагування",
            controls.button_primary("Зберегти", on_click=EditOwnerState.on_save),
            left=controls.button_back(routes.CATALOG_OWNERS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(
            _form_fields(
                EditOwnerState.title,
                EditOwnerState.description,
                EditOwnerState.is_default,
                EditOwnerState.set_title,
                EditOwnerState.set_description,
                EditOwnerState.set_is_default,
            ),
            loading=EditOwnerState.in_process,
            height="100%",
        ),
    )


def _view_position_row(row: BalancePositionRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(
            catalog_ui.truncated_text(row.title, max_width="22rem", weight="medium"),
            align="left",
        ),
        rx.table.cell(rx.text(row.category_title, size="2")),
        rx.table.cell(
            catalog_ui.product_params_badges(
                row.uniq,
                row.divisible,
                row.no_fixed_capacity,
                row.capacity_label,
                row.capacity_unit,
                row.has_excluded,
            )
        ),
        rx.table.cell(
            rx.hstack(
                rx.text(row.total_stock_label, size="2", weight="medium"),
                rx.text(f"({row.units_count_label} {row.whole_unit_label})", size="1", color="gray"),
                spacing="1",
                align="center",
            ),
            white_space="nowrap",
        ),
        rx.table.cell(rx.badge(row.peers_count.to_string(), variant="soft", size="1")),
        align="center",
        cursor=rx.cond(ViewOwnerState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewOwnerState.open_product_row(row.catalog_id),
    )


def _view_unit_row(row: UnitDetailRow) -> rx.Component:
    clickable = ViewOwnerState.can_view_units_report | ViewOwnerState.can_view_products
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(rx.text(row.catalog_title, weight="medium", size="2")),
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
        rx.table.cell(
            rx.cond(
                row.excluded_from_accounting,
                catalog_ui.status_badge("warning", "eye-off", "Поза обліком"),
                catalog_ui.status_badge("positive", "check", "В обліку"),
            )
        ),
        align="center",
        cursor=rx.cond(clickable, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewOwnerState.open_unit_row(row.id, row.catalog_id),
    )


def _view_breakdown_row(row: StorageBreakdownRow) -> rx.Component:
    can_open = rx.cond(
        row.storage_type == StorageType.CLIENT,
        ViewOwnerState.can_view_clients,
        ViewOwnerState.can_view_storages,
    )
    return rx.table.row(
        rx.table.row_header_cell(rx.text(row.storage_title, weight="medium"), align="left"),
        rx.table.cell(row.storage_type_label),
        rx.table.cell(rx.badge(f"{row.units_count} од.", variant="soft", color_scheme="blue", size="1")),
        rx.table.cell(
            rx.cond(
                row.excluded_count > 0,
                catalog_ui.status_badge("warning", "eye-off", f"{row.excluded_count} поза обліком"),
                rx.text("—", color="gray"),
            )
        ),
        align="center",
        cursor=rx.cond(can_open, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewOwnerState.open_breakdown_row(row.storage_type, row.storage_id),
    )


def view_page_content() -> rx.Component:
    stat_strip = catalog_ui.summary_stat_strip(
        catalog_ui.stat_card("Позицій ТМЦ", ViewOwnerState.stat_positions_count.to_string(), icon_name="package"),
        catalog_ui.stat_card("Одиниць на балансі", ViewOwnerState.stat_units_count.to_string(), icon_name="layers"),
        catalog_ui.stat_card("Об'єктів", ViewOwnerState.stat_storages_count.to_string(), icon_name="warehouse"),
        catalog_ui.stat_card(
            "Поза бухобліком",
            ViewOwnerState.stat_excluded_count.to_string(),
            icon_name="eye-off",
            color_scheme="amber",
        ),
    )

    positions_table = rx.cond(
        ViewOwnerState.position_rows.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Позиція ТМЦ", "positions", "title", ViewOwnerState, align="left"),
                        catalog_ui.table_sortable_header("Категорія", "positions", "category", ViewOwnerState),
                        catalog_ui.table_sortable_header("Параметри", "positions", "params", ViewOwnerState),
                        catalog_ui.table_sortable_header("Залишок", "positions", "total_stock", ViewOwnerState),
                        catalog_ui.table_sortable_header("Об'єктів", "positions", "peers_count", ViewOwnerState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewOwnerState.position_rows, _view_position_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewOwnerState.balance_has_more,
                ViewOwnerState.load_more_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Позиції відсутні",
            "За обраними місцями зберігання у цього власника немає активних позицій ТМЦ.",
            icon_name="package-open",
        ),
    )

    units_table = rx.cond(
        ViewOwnerState.unit_rows.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("ID", "units", "id", ViewOwnerState, width="1%"),
                        catalog_ui.table_sortable_header("Позиція ТМЦ", "units", "title", ViewOwnerState),
                        catalog_ui.table_sortable_header("Серійний номер", "units", "serial_number", ViewOwnerState),
                        catalog_ui.table_sortable_header("Залишок", "units", "count", ViewOwnerState),
                        catalog_ui.table_sortable_header("Об'єкт", "units", "storage", ViewOwnerState),
                        catalog_ui.table_sortable_header("Облік", "units", "excluded", ViewOwnerState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewOwnerState.unit_rows, _view_unit_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewOwnerState.balance_has_more,
                ViewOwnerState.load_more_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Одиниці відсутні",
            "За обраними місцями зберігання у цього власника немає активних одиниць.",
            icon_name="package-open",
        ),
    )

    units_tab = rx.vstack(
        catalog_ui.storage_types_filter_bar(ViewOwnerState),
        rx.flex(
            rx.box(
                controls.search_field(
                    rx.input.slot(rx.icon("search", size=14)),
                    value=ViewOwnerState.units_search,
                    on_change=ViewOwnerState.set_units_search,
                    placeholder="Пошук за назвою ТМЦ, SN, об'єктом…",
                    width="100%",
                ),
                flex="1",
                min_width="14rem",
            ),
            catalog_ui.balance_mode_switch(
                ViewOwnerState.balance_mode,
                ViewOwnerState.set_balance_mode,
            ),
            direction=rx.breakpoints(initial="column", sm="row"),
            spacing="3",
            align="center",
            width="100%",
        ),
        rx.cond(
            ViewOwnerState.is_positions_mode,
            positions_table,
            units_table,
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    storages_tab = rx.vstack(
        catalog_ui.storage_types_filter_bar(ViewOwnerState),
        rx.cond(
            ViewOwnerState.breakdown_rows.length() > 0,
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Об'єкт", "storages", "storage_title", ViewOwnerState, align="left"),
                        catalog_ui.table_sortable_header("Тип", "storages", "storage_type", ViewOwnerState),
                        catalog_ui.table_sortable_header("Одиниць", "storages", "units_count", ViewOwnerState),
                        catalog_ui.table_sortable_header("Бухоблік", "storages", "excluded_count", ViewOwnerState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewOwnerState.breakdown_rows, _view_breakdown_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Об'єкти відсутні",
                "За обраними типами місць зберігання немає активних ТМЦ цього власника.",
                icon_name="warehouse",
            ),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    main_tab = titled_section(
        "Інформація",
        rx.data_list.root(
            catalog_ui.data_row("Назва", ViewOwnerState.title),
            catalog_ui.data_row("Опис", ViewOwnerState.description),
            catalog_ui.data_row(
                "За замовчуванням для рухів",
                rx.cond(ViewOwnerState.is_default, "Так", "Ні"),
            ),
            width="100%",
        ),
    )

    hero_card = rx.card(
        rx.hstack(
            rx.vstack(
                rx.text("Власник ТМЦ", size="2", color="gray"),
                rx.heading(ViewOwnerState.title, size="6", weight="bold"),
                spacing="1",
                align="start",
            ),
            rx.spacer(),
            rx.cond(
                ViewOwnerState.is_default,
                catalog_ui.status_badge("accent", "star", "За замовчуванням"),
            ),
            align="center",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )

    tabs_list = rx.tabs.list(
        rx.tabs.trigger("На балансі", value="units"),
        rx.tabs.trigger("За об'єктами", value="storages"),
        rx.tabs.trigger("Основне", value="main"),
        rx.cond(
            ViewOwnerState.get_user_actions.contains(Action.OWNERS_HISTORY),
            rx.tabs.trigger("Історія змін", value="history"),
        ),
        margin_bottom="0.75rem",
    )

    delete_dialog = catalog_ui.safe_delete_dialog(
        is_open=ViewOwnerState.delete_dialog_open,
        on_open_change=ViewOwnerState.set_delete_dialog_open,
        title="Видалення власника",
        item_name=ViewOwnerState.title,
        can_delete=ViewOwnerState.delete_allowed,
        blocked_reason=ViewOwnerState.delete_blocked_reason,
        on_confirm=ViewOwnerState.on_click_delete,
    )

    return catalog_ui.view_360_shell(
        hero_card=hero_card,
        stat_strip=stat_strip,
        tabs_list=tabs_list,
        tab_panels=(
            catalog_ui.tab_scroll_panel(units_tab, value="units"),
            catalog_ui.tab_scroll_panel(storages_tab, value="storages"),
            catalog_ui.tab_scroll_panel(main_tab, value="main"),
            catalog_ui.tab_scroll_panel(history_block(ViewOwnerState), value="history"),
        ),
        active_tab=ViewOwnerState.active_tab,
        on_tab_change=ViewOwnerState.set_active_tab,
        delete_dialog=delete_dialog,
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Власники ТМЦ/Перегляд",
            rx.cond(
                ViewOwnerState.get_user_actions.contains(Action.OWNERS_DELETE),
                controls.button_secondary(
                    "Видалити",
                    color_scheme="red",
                    on_click=ViewOwnerState.open_delete_dialog,
                ),
            ),
            rx.cond(
                ViewOwnerState.get_user_actions.contains(Action.OWNERS_EDIT),
                controls.button_primary("Редагувати", on_click=ViewOwnerState.on_click_edit),
            ),
            left=controls.button_back(routes.CATALOG_OWNERS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewOwnerState.in_process, height="100%"),
        scroll=False,
    )
