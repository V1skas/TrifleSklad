import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType, storage_type_list
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    CatalogMovementRow,
    StorageRow,
    UnitDetailRow,
)
from TrifleSklad.states.catalog_inspector_mixin import resize_catalog_table_event
from TrifleSklad.states.storage import (
    AddStorageState,
    EditStorageState,
    ListStorageState,
    ViewStorageState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper, titled_section

_STORAGE_CHIPS = [
    ("all", "Усі"),
    ("warehouse", "Склади"),
    ("site", "Тех. площадки"),
    ("department", "Відділи"),
    ("empty", "Порожні"),
    ("default", "За замовчуванням"),
]


def _table_row(item: StorageRow) -> rx.Component:
    is_selected = ListStorageState.is_drawer_open & (ListStorageState.selected_id == item.id)
    return rx.table.row(
        rx.table.row_header_cell(
            rx.hstack(
                catalog_ui.truncated_text(item.title, max_width="18rem", weight="medium"),
                rx.cond(
                    item.is_default,
                    catalog_ui.status_badge("accent", "star", "Основний"),
                ),
                spacing="2",
                align="center",
            ),
            align="left",
        ),
        rx.table.cell(rx.badge(item.type_label, variant="soft", color_scheme="gray", size="1")),
        rx.cond(
            ~ListStorageState.is_drawer_open,
            rx.table.cell(
                catalog_ui.truncated_text(
                    rx.cond(item.address != "", item.address, "—"),
                    max_width="18rem",
                    color=rx.cond(item.address != "", rx.color("gray", 12), rx.color("gray", 9)),
                    tooltip_text=item.address,
                )
            ),
        ),
        rx.table.cell(
            catalog_ui.truncated_text(item.responsible_fio, max_width="14rem"),
        ),
        rx.table.cell(
            rx.hstack(
                rx.badge(f"{item.units_count} од.", variant="soft", color_scheme="blue", size="1"),
                rx.text(f"({item.catalog_positions_count} поз.)", size="1", color="gray"),
                spacing="1",
                align="center",
            ),
            white_space="nowrap",
        ),
        rx.table.cell(
            rx.cond(
                ListStorageState.get_user_actions.contains(Action.STORAGE_VIEW),
                rx.tooltip(
                    rx.icon_button(
                        rx.icon("external-link", size=14),
                        variant="ghost",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            ListStorageState.open_view_360(item.id),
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
        on_click=ListStorageState.open_row_drawer(item.id),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("Назва", "title", ListStorageState, align="left"),
                sortable_column_header("Тип", "type", ListStorageState),
                rx.cond(
                    ~ListStorageState.is_drawer_open,
                    sortable_column_header("Адреса", "address", ListStorageState),
                ),
                sortable_column_header("Відповідальний", "responsible", ListStorageState),
                sortable_column_header("Одиниць", "units_count", ListStorageState),
                rx.table.column_header_cell("", width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListStorageState.items, _table_row)),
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
                rx.text(f"{row.category_title} • власників: {row.peers_count}", size="1", color="gray"),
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
        cursor=rx.cond(ListStorageState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListStorageState.open_product_row(row.catalog_id),
    )


def _drawer_unit_row(row: UnitDetailRow) -> rx.Component:
    clickable = ListStorageState.can_view_units_report | ListStorageState.can_view_products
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
                        f"SN: {row.serial_number} • {row.owner_title}",
                        f"ID #{row.id} • {row.owner_title}",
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
        on_click=ListStorageState.open_unit_row(row.id, row.catalog_id),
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
            spacing="1",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        size="1",
        width="100%",
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListStorageState.open_movement_row(row.url),
    )


def _storage_drawer() -> rx.Component:
    header_actions = rx.hstack(
        rx.cond(
            ListStorageState.get_user_actions.contains(Action.STORAGE_VIEW),
            rx.button(
                rx.icon("maximize-2", size=13),
                "Картка 360°",
                variant="soft",
                size="1",
                type="button",
                on_click=ListStorageState.open_view_360(ListStorageState.selected_id),
            ),
        ),
        rx.cond(
            ListStorageState.get_user_actions.contains(Action.STORAGE_EDIT),
            rx.button(
                rx.icon("pencil", size=13),
                "Редагувати",
                variant="soft",
                size="1",
                type="button",
                on_click=ListStorageState.open_edit_form(ListStorageState.selected_id),
            ),
        ),
        rx.cond(
            ListStorageState.get_user_actions.contains(Action.STORAGE_DELETE),
            rx.icon_button(
                rx.icon("trash-2", size=13),
                variant="soft",
                color_scheme="red",
                size="1",
                type="button",
                on_click=ListStorageState.request_delete_selected,
            ),
        ),
        wrap="wrap",
        spacing="2",
        width="100%",
    )

    units_tab = rx.vstack(
        catalog_ui.balance_mode_switch(
            ListStorageState.insp_balance_mode,
            ListStorageState.set_insp_balance_mode,
        ),
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ListStorageState.insp_units_search,
            on_change=ListStorageState.set_insp_units_search,
            placeholder="Пошук за позицією, SN, власником…",
            width="100%",
        ),
        rx.cond(
            ListStorageState.is_insp_positions_mode,
            rx.cond(
                ListStorageState.insp_positions.length() > 0,
                rx.vstack(
                    rx.foreach(ListStorageState.insp_positions, _drawer_position_row),
                    catalog_ui.load_more_button(
                        ListStorageState.insp_balance_has_more,
                        ListStorageState.load_more_insp_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "ТМЦ відсутні",
                    "На цьому об'єкті зараз немає активних позицій.",
                    icon_name="package-open",
                ),
            ),
            rx.cond(
                ListStorageState.insp_units.length() > 0,
                rx.vstack(
                    rx.foreach(ListStorageState.insp_units, _drawer_unit_row),
                    catalog_ui.load_more_button(
                        ListStorageState.insp_balance_has_more,
                        ListStorageState.load_more_insp_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "ТМЦ відсутні",
                    "На цьому об'єкті зараз немає активних одиниць.",
                    icon_name="package-open",
                ),
            ),
        ),
        spacing="2",
        width="100%",
        align="stretch",
    )

    summary_tab = rx.data_list.root(
        catalog_ui.data_row("Тип", ListStorageState.drawer_type_label),
        catalog_ui.data_row("Адреса", ListStorageState.drawer_address),
        catalog_ui.data_row("Відповідальний", ListStorageState.drawer_responsible),
        catalog_ui.data_row("Позицій ТМЦ", ListStorageState.insp_positions_count.to_string()),
        catalog_ui.data_row("Одиниць", ListStorageState.insp_units_count.to_string()),
        catalog_ui.data_row("Поза обліком", ListStorageState.insp_excluded_count.to_string()),
        catalog_ui.data_row(
            "За замовчуванням",
            rx.cond(ListStorageState.drawer_is_default, "Так", "Ні"),
        ),
        catalog_ui.data_row("Опис", ListStorageState.drawer_description),
        width="100%",
    )

    movements_tab = rx.cond(
        ListStorageState.insp_movements.length() > 0,
        rx.vstack(
            rx.foreach(ListStorageState.insp_movements, _drawer_movement_row),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        catalog_ui.empty_state(
            "Рухів не знайдено",
            "За цим об'єктом ще не оформлювались рухи.",
            icon_name="arrow-left-right",
        ),
    )

    tabs_root = rx.tabs.root(
        rx.tabs.list(
            rx.tabs.trigger("ТМЦ", value="units"),
            rx.tabs.trigger("Зведення", value="summary"),
            rx.tabs.trigger("Рухи", value="movements"),
            rx.cond(
                ListStorageState.get_user_actions.contains(Action.STORAGE_HISTORY),
                rx.tabs.trigger("Історія", value="history"),
            ),
            margin_bottom="0.75rem",
        ),
        rx.tabs.content(units_tab, value="units"),
        rx.tabs.content(summary_tab, value="summary"),
        rx.tabs.content(movements_tab, value="movements"),
        rx.tabs.content(history_block(ListStorageState), value="history"),
        value=ListStorageState.active_drawer_tab,
        on_change=ListStorageState.set_drawer_tab,
        width="100%",
    )

    return catalog_ui.inspector_drawer(
        eyebrow="Об'єкт підприємства",
        title=ListStorageState.drawer_title,
        subtitle=ListStorageState.drawer_subtitle,
        header_actions=header_actions,
        tabs_root=tabs_root,
        on_close=ListStorageState.close_drawer,
        loading=ListStorageState.drawer_loading,
    )


def list_page_content() -> rx.Component:
    main_block = catalog_ui.paginated_table_shell(
        rx.cond(
            ListStorageState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Об'єкти не знайдені",
                "Спробуйте змінити рядок пошуку або фільтр-чіп.",
                icon_name="warehouse",
                action_label="Скинути фільтри",
                on_action=ListStorageState.reset_all_filters,
            ),
        ),
        pagination(ListStorageState),
        resize_catalog_table_event(ListStorageState.apply_viewport_page_size),
    )

    return rx.vstack(
        rx.box(
            catalog_ui.search_and_chips_bar(
                search_value=ListStorageState.search_str,
                on_search=ListStorageState.set_search_str,
                placeholder="Пошук за назвою, адресою або відповідальним…",
                chips=_STORAGE_CHIPS,
                active_chip=ListStorageState.chip_filter,
                on_chip=ListStorageState.set_chip_filter,
                show_reset=ListStorageState.has_active_filters,
                on_reset=ListStorageState.reset_all_filters,
            ),
            flex_shrink="0",
            width="100%",
        ),
        catalog_ui.split_workspace(
            main_block,
            _storage_drawer(),
            ListStorageState.is_drawer_open,
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ListStorageState.delete_dialog_open,
            on_open_change=ListStorageState.set_delete_dialog_open,
            title="Видалення об'єкта",
            item_name=ListStorageState.delete_target_title,
            can_delete=ListStorageState.delete_allowed,
            blocked_reason=ListStorageState.delete_blocked_reason,
            on_confirm=ListStorageState.confirm_delete,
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
            "Об'єкти підприємства",
            rx.cond(
                ListStorageState.get_user_actions.contains(Action.STORAGE_CREATE),
                controls.button_primary("Створити", on_click=ListStorageState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListStorageState.in_progress, height="100%"),
        on_mount=ListStorageState.on_load,
        scroll=False,
    )


def _type_select(value, on_change) -> rx.Component:
    return rx.select.root(
        rx.select.trigger(placeholder="Оберіть тип", width="100%"),
        rx.select.content(
            *[
                rx.select.item(title, value=str(t))
                for t, title in storage_type_list.items()
                if t != StorageType.CLIENT
            ],
            width="100%",
        ),
        value=value,
        on_change=on_change,
    )


def _worker_select(value, on_change, workers) -> rx.Component:
    return rx.select.root(
        rx.select.trigger(placeholder="Оберіть відповідального", width="100%"),
        rx.select.content(
            rx.foreach(workers, lambda w: rx.select.item(w[1], value=w[0])),
            width="100%",
        ),
        value=value,
        on_change=on_change,
    )


def _form_fields(state) -> rx.Component:
    return rx.grid(
        titled_section(
            "Основна інформація",
            rx.text("*Тип", weight="medium", size="2"),
            _type_select(state.storage_type_id, state.set_storage_type_id),
            rx.text("*Назва", weight="medium", size="2"),
            controls.input_field(
                value=state.title,
                on_change=state.set_title,
                placeholder="Назва",
                width="100%",
            ),
            rx.text("Опис", weight="medium", size="2"),
            controls.text_area_field(
                value=state.description,
                on_change=state.set_description,
                placeholder="Опис",
                width="100%",
            ),
        ),
        titled_section(
            "Адреса та відповідальний",
            rx.text("Адреса", weight="medium", size="2"),
            controls.input_field(
                value=state.address,
                on_change=state.set_address,
                placeholder="Адреса",
                width="100%",
            ),
            rx.text("*Відповідальний", weight="medium", size="2"),
            _worker_select(state.id_responsible, state.set_id_responsible, state.list_workers),
            rx.hstack(
                rx.switch(checked=state.is_default, on_change=state.set_is_default),
                rx.text("За замовчуванням для рухів", size="2"),
                align="center",
                spacing="2",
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
            "Об'єкти підприємства/Додавання",
            controls.button_primary("Зберегти", on_click=AddStorageState.on_save),
            left=controls.button_back(routes.CATALOG_STORAGES, label="Скасувати"),
            width="100%",
        ),
        _form_fields(AddStorageState),
        on_mount=AddStorageState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Об'єкти підприємства/Редагування",
            controls.button_primary("Зберегти", on_click=EditStorageState.on_save),
            left=controls.button_back(routes.CATALOG_STORAGES, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(_form_fields(EditStorageState), loading=EditStorageState.in_process, height="100%"),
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
        cursor=rx.cond(ViewStorageState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewStorageState.open_product_row(row.catalog_id),
    )


def _view_unit_row(row: UnitDetailRow) -> rx.Component:
    clickable = ViewStorageState.can_view_units_report | ViewStorageState.can_view_products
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
        rx.table.cell(row.owner_title),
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
        on_click=ViewStorageState.open_unit_row(row.id, row.catalog_id),
    )


def _view_movement_row(row: CatalogMovementRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(rx.badge(row.type_label, variant="soft", color_scheme="blue", size="1")),
        rx.table.cell(row.date, white_space="nowrap"),
        rx.table.cell(row.route),
        rx.table.cell(row.status_label),
        align="center",
        on_click=rx.redirect(row.url),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def view_page_content() -> rx.Component:
    stat_strip = catalog_ui.summary_stat_strip(
        catalog_ui.stat_card("Позицій ТМЦ", ViewStorageState.insp_positions_count.to_string(), icon_name="package"),
        catalog_ui.stat_card("Одиниць на балансі", ViewStorageState.insp_units_count.to_string(), icon_name="layers"),
        catalog_ui.stat_card(
            "Поза бухобліком",
            ViewStorageState.insp_excluded_count.to_string(),
            icon_name="eye-off",
            color_scheme="amber",
        ),
    )

    positions_table = rx.cond(
        ViewStorageState.insp_positions.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Позиція ТМЦ", "positions", "title", ViewStorageState, align="left"),
                        catalog_ui.table_sortable_header("Категорія", "positions", "category", ViewStorageState),
                        catalog_ui.table_sortable_header("Параметри", "positions", "params", ViewStorageState),
                        catalog_ui.table_sortable_header("Залишок", "positions", "total_stock", ViewStorageState),
                        catalog_ui.table_sortable_header("Власників", "positions", "peers_count", ViewStorageState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewStorageState.insp_positions, _view_position_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewStorageState.insp_balance_has_more,
                ViewStorageState.load_more_insp_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Позиції відсутні",
            "На цьому об'єкті немає активних позицій ТМЦ.",
            icon_name="package-open",
        ),
    )

    units_table = rx.cond(
        ViewStorageState.insp_units.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("ID", "units", "id", ViewStorageState, width="1%"),
                        catalog_ui.table_sortable_header("Позиція ТМЦ", "units", "title", ViewStorageState),
                        catalog_ui.table_sortable_header("Серійний номер", "units", "serial_number", ViewStorageState),
                        catalog_ui.table_sortable_header("Залишок", "units", "count", ViewStorageState),
                        catalog_ui.table_sortable_header("Власник", "units", "owner", ViewStorageState),
                        catalog_ui.table_sortable_header("Облік", "units", "excluded", ViewStorageState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewStorageState.insp_units, _view_unit_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewStorageState.insp_balance_has_more,
                ViewStorageState.load_more_insp_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Одиниці відсутні",
            "На цьому об'єкті немає активних ТМЦ.",
            icon_name="package-open",
        ),
    )

    units_tab = rx.vstack(
        rx.flex(
            rx.box(
                controls.search_field(
                    rx.input.slot(rx.icon("search", size=14)),
                    value=ViewStorageState.insp_units_search,
                    on_change=ViewStorageState.set_insp_units_search,
                    placeholder="Пошук за назвою ТМЦ, SN, власником…",
                    width="100%",
                ),
                flex="1",
                min_width="14rem",
            ),
            catalog_ui.balance_mode_switch(
                ViewStorageState.insp_balance_mode,
                ViewStorageState.set_insp_balance_mode,
            ),
            direction=rx.breakpoints(initial="column", sm="row"),
            spacing="3",
            align="center",
            width="100%",
        ),
        rx.cond(
            ViewStorageState.is_insp_positions_mode,
            positions_table,
            units_table,
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    movements_tab = rx.vstack(
        catalog_ui.movement_types_filter_bar(ViewStorageState),
        rx.cond(
            ViewStorageState.insp_movements.length() > 0,
            rx.vstack(
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            catalog_ui.table_sortable_header("№", "movements", "id", ViewStorageState, width="1%"),
                            catalog_ui.table_sortable_header("Тип", "movements", "type", ViewStorageState),
                            catalog_ui.table_sortable_header("Дата", "movements", "date", ViewStorageState),
                            catalog_ui.table_sortable_header("Маршрут", "movements", "route", ViewStorageState),
                            catalog_ui.table_sortable_header("Статус", "movements", "status", ViewStorageState),
                            align="center",
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(rx.foreach(ViewStorageState.insp_movements, _view_movement_row)),
                    variant="surface",
                    width="100%",
                ),
                catalog_ui.load_more_button(
                    ViewStorageState.insp_movements_has_more,
                    ViewStorageState.load_more_movements,
                ),
                spacing="2",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Рухів не знайдено",
                "За цим об'єктом не знайдено документів руху за обраними типами.",
                icon_name="arrow-left-right",
            ),
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    main_tab = titled_section(
        "Інформація",
        rx.data_list.root(
            catalog_ui.data_row("Тип", ViewStorageState.storage_type),
            catalog_ui.data_row("Назва", ViewStorageState.title),
            catalog_ui.data_row("Адреса", ViewStorageState.address),
            catalog_ui.data_row("Відповідальний", ViewStorageState.responsible),
            catalog_ui.data_row("Опис", ViewStorageState.description),
            catalog_ui.data_row(
                "За замовчуванням для рухів",
                rx.cond(ViewStorageState.is_default, "Так", "Ні"),
            ),
            width="100%",
        ),
    )

    hero_card = rx.card(
        rx.hstack(
            rx.vstack(
                rx.text(ViewStorageState.storage_type, size="2", color="gray"),
                rx.heading(ViewStorageState.title, size="6", weight="bold"),
                spacing="1",
                align="start",
            ),
            rx.spacer(),
            rx.cond(
                ViewStorageState.is_default,
                catalog_ui.status_badge("accent", "star", "За замовчуванням"),
            ),
            align="center",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )

    tabs_list = rx.tabs.list(
        rx.tabs.trigger("ТМЦ на об'єкті", value="units"),
        rx.tabs.trigger("Рухи", value="movements"),
        rx.tabs.trigger("Основне", value="main"),
        rx.cond(
            ViewStorageState.get_user_actions.contains(Action.STORAGE_HISTORY),
            rx.tabs.trigger("Історія змін", value="history"),
        ),
        margin_bottom="0.75rem",
    )

    delete_dialog = catalog_ui.safe_delete_dialog(
        is_open=ViewStorageState.delete_dialog_open,
        on_open_change=ViewStorageState.set_delete_dialog_open,
        title="Видалення об'єкта",
        item_name=ViewStorageState.title,
        can_delete=ViewStorageState.delete_allowed,
        blocked_reason=ViewStorageState.delete_blocked_reason,
        on_confirm=ViewStorageState.on_click_delete,
    )

    return catalog_ui.view_360_shell(
        hero_card=hero_card,
        stat_strip=stat_strip,
        tabs_list=tabs_list,
        tab_panels=(
            catalog_ui.tab_scroll_panel(units_tab, value="units"),
            catalog_ui.tab_scroll_panel(movements_tab, value="movements"),
            catalog_ui.tab_scroll_panel(main_tab, value="main"),
            catalog_ui.tab_scroll_panel(history_block(ViewStorageState), value="history"),
        ),
        active_tab=ViewStorageState.active_tab,
        on_tab_change=ViewStorageState.set_active_tab,
        delete_dialog=delete_dialog,
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Об'єкти підприємства/Перегляд",
            rx.cond(
                ViewStorageState.get_user_actions.contains(Action.STORAGE_DELETE),
                controls.button_secondary(
                    "Видалити",
                    color_scheme="red",
                    on_click=ViewStorageState.open_delete_dialog,
                ),
            ),
            rx.cond(
                ViewStorageState.get_user_actions.contains(Action.STORAGE_EDIT),
                controls.button_primary("Редагувати", on_click=ViewStorageState.on_click_edit),
            ),
            left=controls.button_back(routes.CATALOG_STORAGES, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewStorageState.in_process, height="100%"),
        scroll=False,
    )
