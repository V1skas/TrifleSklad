import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import (
    BalancePositionRow,
    CatalogMovementRow,
    ClientDeviceRow,
    ClientRow,
)
from TrifleSklad.states.catalog_inspector_mixin import resize_catalog_table_event
from TrifleSklad.states.client import (
    AddClientState,
    EditClientState,
    ListClientState,
    ViewClientState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper, titled_section

_CLIENT_CHIPS = [
    ("all", "Усі"),
    ("with_equipment", "З обладнанням"),
    ("empty", "Без обладнання"),
]


def _table_row(item: ClientRow) -> rx.Component:
    is_selected = ListClientState.is_drawer_open & (ListClientState.selected_id == item.id)
    return rx.table.row(
        rx.table.row_header_cell(
            catalog_ui.truncated_text(item.title, max_width="18rem", weight="medium"),
            align="left",
        ),
        rx.cond(
            ~ListClientState.is_drawer_open,
            rx.table.cell(
                catalog_ui.truncated_text(
                    rx.cond(item.address != "", item.address, "—"),
                    max_width="16rem",
                    color=rx.cond(item.address != "", rx.color("gray", 12), rx.color("gray", 9)),
                    tooltip_text=item.address,
                )
            ),
        ),
        rx.table.cell(
            rx.cond(
                item.contract_number != "—",
                rx.badge(item.contract_number, variant="soft", color_scheme="blue", size="1"),
                rx.text("—", color="gray", size="2"),
            )
        ),
        rx.table.cell(catalog_ui.truncated_text(item.responsible_fio, max_width="14rem")),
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
                ListClientState.get_user_actions.contains(Action.CLIENT_VIEW),
                rx.tooltip(
                    rx.icon_button(
                        rx.icon("external-link", size=14),
                        variant="ghost",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            ListClientState.open_view_360(item.id),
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
        on_click=ListClientState.open_row_drawer(item.id),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("Клієнт", "title", ListClientState, align="left"),
                rx.cond(
                    ~ListClientState.is_drawer_open,
                    sortable_column_header("Адреса", "address", ListClientState),
                ),
                rx.table.column_header_cell("Договір", color=rx.color("accent", 2)),
                sortable_column_header("Відповідальний", "responsible", ListClientState),
                sortable_column_header("Обладнання", "units_count", ListClientState),
                rx.table.column_header_cell("", width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListClientState.items, _table_row)),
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
        cursor=rx.cond(ListClientState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListClientState.open_product_row(row.catalog_id),
    )


def _drawer_device_row(row: ClientDeviceRow) -> rx.Component:
    clickable = ListClientState.can_view_units_report | ListClientState.can_view_products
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
                        f"SN: {row.serial_number}",
                        f"ID #{row.id}",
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
            rx.hstack(
                rx.text(
                    f"Договір: {row.contract_number} • {row.installation_address}",
                    size="1",
                    color="gray",
                ),
                rx.spacer(),
                rx.cond(
                    ListClientState.can_view_client_issues & (row.movement_url != ""),
                    rx.button(
                        "Видача →",
                        variant="ghost",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            ListClientState.open_movement_row(row.movement_url),
                        ],
                    ),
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
        on_click=ListClientState.open_unit_row(row.id, row.catalog_id),
    )


def _drawer_issue_row(row: CatalogMovementRow) -> rx.Component:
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
        on_click=ListClientState.open_movement_row(row.url),
    )


def _client_drawer() -> rx.Component:
    header_actions = rx.hstack(
        rx.cond(
            ListClientState.get_user_actions.contains(Action.CLIENT_VIEW),
            rx.button(
                rx.icon("maximize-2", size=13),
                "Картка 360°",
                variant="soft",
                size="1",
                type="button",
                on_click=ListClientState.open_view_360(ListClientState.selected_id),
            ),
        ),
        rx.cond(
            ListClientState.get_user_actions.contains(Action.CLIENT_EDIT),
            rx.button(
                rx.icon("pencil", size=13),
                "Редагувати",
                variant="soft",
                size="1",
                type="button",
                on_click=ListClientState.open_edit_form(ListClientState.selected_id),
            ),
        ),
        rx.cond(
            ListClientState.get_user_actions.contains(Action.CLIENT_DELETE),
            rx.icon_button(
                rx.icon("trash-2", size=13),
                variant="soft",
                color_scheme="red",
                size="1",
                type="button",
                on_click=ListClientState.request_delete_selected,
            ),
        ),
        wrap="wrap",
        spacing="2",
        width="100%",
    )

    devices_tab = rx.vstack(
        catalog_ui.balance_mode_switch(
            ListClientState.insp_balance_mode,
            ListClientState.set_insp_balance_mode,
        ),
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ListClientState.insp_units_search,
            on_change=ListClientState.set_insp_units_search,
            placeholder="Пошук за обладнанням, SN…",
            width="100%",
        ),
        rx.cond(
            ListClientState.is_insp_positions_mode,
            rx.cond(
                ListClientState.insp_positions.length() > 0,
                rx.vstack(
                    rx.foreach(ListClientState.insp_positions, _drawer_position_row),
                    catalog_ui.load_more_button(
                        ListClientState.insp_balance_has_more,
                        ListClientState.load_more_insp_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "Обладнання відсутнє",
                    "За цим клієнтом зараз не закріплено жодної позиції.",
                    icon_name="package-open",
                ),
            ),
            rx.cond(
                ListClientState.insp_devices.length() > 0,
                rx.vstack(
                    rx.foreach(ListClientState.insp_devices, _drawer_device_row),
                    catalog_ui.load_more_button(
                        ListClientState.insp_balance_has_more,
                        ListClientState.load_more_insp_units,
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "Обладнання відсутнє",
                    "За цим клієнтом зараз не закріплено жодної одиниці.",
                    icon_name="package-open",
                ),
            ),
        ),
        spacing="2",
        width="100%",
        align="stretch",
    )

    summary_tab = rx.data_list.root(
        catalog_ui.data_row("Останній договір", ListClientState.drawer_contract),
        catalog_ui.data_row("Адреса", ListClientState.drawer_address),
        catalog_ui.data_row("Відповідальний", ListClientState.drawer_responsible),
        catalog_ui.data_row("Позицій ТМЦ", ListClientState.insp_positions_count.to_string()),
        catalog_ui.data_row("Одиниць", ListClientState.insp_units_count.to_string()),
        catalog_ui.data_row("Поза обліком", ListClientState.insp_excluded_count.to_string()),
        catalog_ui.data_row("Опис", ListClientState.drawer_description),
        width="100%",
    )

    issues_tab = rx.cond(
        ListClientState.insp_movements.length() > 0,
        rx.vstack(
            rx.foreach(ListClientState.insp_movements, _drawer_issue_row),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        catalog_ui.empty_state(
            "Видач не знайдено",
            "Цьому клієнту ще не оформлювались видачі чи повернення.",
            icon_name="arrow-left-right",
        ),
    )

    tabs_root = rx.tabs.root(
        rx.tabs.list(
            rx.tabs.trigger("Пристрої", value="devices"),
            rx.tabs.trigger("Зведення", value="summary"),
            rx.tabs.trigger("Видачі", value="issues"),
            rx.cond(
                ListClientState.get_user_actions.contains(Action.CLIENT_HISTORY),
                rx.tabs.trigger("Історія", value="history"),
            ),
            margin_bottom="0.75rem",
        ),
        rx.tabs.content(devices_tab, value="devices"),
        rx.tabs.content(summary_tab, value="summary"),
        rx.tabs.content(issues_tab, value="issues"),
        rx.tabs.content(history_block(ListClientState), value="history"),
        value=ListClientState.active_drawer_tab,
        on_change=ListClientState.set_drawer_tab,
        width="100%",
    )

    return catalog_ui.inspector_drawer(
        eyebrow="Клієнт",
        title=ListClientState.drawer_title,
        subtitle=ListClientState.drawer_subtitle,
        header_actions=header_actions,
        tabs_root=tabs_root,
        on_close=ListClientState.close_drawer,
        loading=ListClientState.drawer_loading,
    )


def list_page_content() -> rx.Component:
    main_block = catalog_ui.paginated_table_shell(
        rx.cond(
            ListClientState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Клієнтів не знайдено",
                "Спробуйте змінити рядок пошуку або фільтр-чіп.",
                icon_name="users",
                action_label="Скинути фільтри",
                on_action=ListClientState.reset_all_filters,
            ),
        ),
        pagination(ListClientState),
        resize_catalog_table_event(ListClientState.apply_viewport_page_size),
    )

    return rx.vstack(
        rx.box(
            catalog_ui.search_and_chips_bar(
                search_value=ListClientState.search_str,
                on_search=ListClientState.set_search_str,
                placeholder="Пошук за назвою, адресою, номером договору або відповідальним…",
                chips=_CLIENT_CHIPS,
                active_chip=ListClientState.chip_filter,
                on_chip=ListClientState.set_chip_filter,
                show_reset=ListClientState.has_active_filters,
                on_reset=ListClientState.reset_all_filters,
            ),
            flex_shrink="0",
            width="100%",
        ),
        catalog_ui.split_workspace(
            main_block,
            _client_drawer(),
            ListClientState.is_drawer_open,
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ListClientState.delete_dialog_open,
            on_open_change=ListClientState.set_delete_dialog_open,
            title="Видалення клієнта",
            item_name=ListClientState.delete_target_title,
            can_delete=ListClientState.delete_allowed,
            blocked_reason=ListClientState.delete_blocked_reason,
            on_confirm=ListClientState.confirm_delete,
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
            "Клієнти",
            rx.cond(
                ListClientState.get_user_actions.contains(Action.CLIENT_CREATE),
                controls.button_primary("Створити", on_click=ListClientState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListClientState.in_progress, height="100%"),
        on_mount=ListClientState.on_load,
        scroll=False,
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
            rx.text("*Назва", weight="medium", size="2"),
            controls.input_field(
                value=state.title,
                on_change=state.set_title,
                placeholder="Назва / ПІБ клієнта",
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
            "Клієнти/Додавання",
            controls.button_primary("Зберегти", on_click=AddClientState.on_save),
            left=controls.button_back(routes.CATALOG_CLIENTS, label="Скасувати"),
            width="100%",
        ),
        _form_fields(AddClientState),
        on_mount=AddClientState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Клієнти/Редагування",
            controls.button_primary("Зберегти", on_click=EditClientState.on_save),
            left=controls.button_back(routes.CATALOG_CLIENTS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(_form_fields(EditClientState), loading=EditClientState.in_process, height="100%"),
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
        cursor=rx.cond(ViewClientState.can_view_products, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ViewClientState.open_product_row(row.catalog_id),
    )


def _view_device_row(row: ClientDeviceRow) -> rx.Component:
    clickable = ViewClientState.can_view_units_report | ViewClientState.can_view_products
    return rx.table.row(
        rx.table.row_header_cell(
            rx.text(row.catalog_title, weight="medium"),
            align="left",
        ),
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
        rx.table.cell(
            rx.cond(
                ViewClientState.can_view_client_issues & (row.movement_url != ""),
                rx.button(
                    row.contract_number,
                    variant="ghost",
                    size="1",
                    type="button",
                    on_click=[
                        rx.stop_propagation,
                        ViewClientState.open_movement_row(row.movement_url),
                    ],
                ),
                rx.text(row.contract_number),
            )
        ),
        rx.table.cell(row.installation_address),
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
        on_click=ViewClientState.open_unit_row(row.id, row.catalog_id),
    )


def _view_issue_row(row: CatalogMovementRow) -> rx.Component:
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
        catalog_ui.stat_card("Позицій ТМЦ", ViewClientState.insp_positions_count.to_string(), icon_name="package"),
        catalog_ui.stat_card("Обладнання (од.)", ViewClientState.insp_units_count.to_string(), icon_name="layers"),
        catalog_ui.stat_card(
            "Поза бухобліком",
            ViewClientState.insp_excluded_count.to_string(),
            icon_name="eye-off",
            color_scheme="amber",
        ),
    )

    positions_table = rx.cond(
        ViewClientState.insp_positions.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Обладнання", "positions", "title", ViewClientState, align="left"),
                        catalog_ui.table_sortable_header("Категорія", "positions", "category", ViewClientState),
                        catalog_ui.table_sortable_header("Параметри", "positions", "params", ViewClientState),
                        catalog_ui.table_sortable_header("К-сть / залишок", "positions", "total_stock", ViewClientState),
                        catalog_ui.table_sortable_header("Власників", "positions", "peers_count", ViewClientState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewClientState.insp_positions, _view_position_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewClientState.insp_balance_has_more,
                ViewClientState.load_more_insp_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Обладнання відсутнє",
            "За цим клієнтом немає закріплених позицій.",
            icon_name="package-open",
        ),
    )

    devices_table = rx.cond(
        ViewClientState.insp_devices.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("Обладнання", "devices", "title", ViewClientState, align="left"),
                        catalog_ui.table_sortable_header("Серійний номер", "devices", "serial_number", ViewClientState),
                        catalog_ui.table_sortable_header("К-сть / залишок", "devices", "count", ViewClientState),
                        catalog_ui.table_sortable_header("Договір", "devices", "contract_number", ViewClientState),
                        catalog_ui.table_sortable_header("Адреса монтажу", "devices", "installation_address", ViewClientState),
                        catalog_ui.table_sortable_header("Власник", "devices", "owner", ViewClientState),
                        catalog_ui.table_sortable_header("Облік", "devices", "excluded", ViewClientState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewClientState.insp_devices, _view_device_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewClientState.insp_balance_has_more,
                ViewClientState.load_more_insp_units,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Обладнання відсутнє",
            "За цим клієнтом немає закріплених одиниць.",
            icon_name="package-open",
        ),
    )

    devices_tab = rx.vstack(
        rx.flex(
            rx.box(
                controls.search_field(
                    rx.input.slot(rx.icon("search", size=14)),
                    value=ViewClientState.insp_units_search,
                    on_change=ViewClientState.set_insp_units_search,
                    placeholder="Пошук за обладнанням, SN, власником…",
                    width="100%",
                ),
                flex="1",
                min_width="14rem",
            ),
            catalog_ui.balance_mode_switch(
                ViewClientState.insp_balance_mode,
                ViewClientState.set_insp_balance_mode,
            ),
            direction=rx.breakpoints(initial="column", sm="row"),
            spacing="3",
            align="center",
            width="100%",
        ),
        rx.cond(
            ViewClientState.is_insp_positions_mode,
            positions_table,
            devices_table,
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    issues_tab = rx.vstack(
        catalog_ui.movement_types_filter_bar(ViewClientState),
        rx.cond(
            ViewClientState.insp_movements.length() > 0,
            rx.vstack(
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            catalog_ui.table_sortable_header("№", "issues", "id", ViewClientState, width="1%"),
                            catalog_ui.table_sortable_header("Тип", "issues", "type", ViewClientState),
                            catalog_ui.table_sortable_header("Дата", "issues", "date", ViewClientState),
                            catalog_ui.table_sortable_header("Маршрут", "issues", "route", ViewClientState),
                            catalog_ui.table_sortable_header("Статус", "issues", "status", ViewClientState),
                            align="center",
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(rx.foreach(ViewClientState.insp_movements, _view_issue_row)),
                    variant="surface",
                    width="100%",
                ),
                catalog_ui.load_more_button(
                    ViewClientState.insp_movements_has_more,
                    ViewClientState.load_more_issues,
                ),
                spacing="2",
                width="100%",
            ),
            catalog_ui.empty_state(
                "Видач не знайдено",
                "За цим клієнтом не знайдено документів за обраними типами.",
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
            catalog_ui.data_row("Назва", ViewClientState.title),
            catalog_ui.data_row("Адреса", ViewClientState.address),
            catalog_ui.data_row("Відповідальний", ViewClientState.responsible),
            catalog_ui.data_row("Опис", ViewClientState.description),
            catalog_ui.data_row(
                "За замовчуванням для рухів",
                rx.cond(ViewClientState.is_default, "Так", "Ні"),
            ),
            width="100%",
        ),
    )

    hero_card = rx.card(
        rx.vstack(
            rx.text("Клієнт", size="2", color="gray"),
            rx.heading(ViewClientState.title, size="6", weight="bold"),
            spacing="1",
            align="start",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )

    tabs_list = rx.tabs.list(
        rx.tabs.trigger("Пристрої", value="devices"),
        rx.tabs.trigger("Видачі", value="issues"),
        rx.tabs.trigger("Основне", value="main"),
        rx.cond(
            ViewClientState.get_user_actions.contains(Action.CLIENT_HISTORY),
            rx.tabs.trigger("Історія змін", value="history"),
        ),
        margin_bottom="0.75rem",
    )

    delete_dialog = catalog_ui.safe_delete_dialog(
        is_open=ViewClientState.delete_dialog_open,
        on_open_change=ViewClientState.set_delete_dialog_open,
        title="Видалення клієнта",
        item_name=ViewClientState.title,
        can_delete=ViewClientState.delete_allowed,
        blocked_reason=ViewClientState.delete_blocked_reason,
        on_confirm=ViewClientState.on_click_delete,
    )

    return catalog_ui.view_360_shell(
        hero_card=hero_card,
        stat_strip=stat_strip,
        tabs_list=tabs_list,
        tab_panels=(
            catalog_ui.tab_scroll_panel(devices_tab, value="devices"),
            catalog_ui.tab_scroll_panel(issues_tab, value="issues"),
            catalog_ui.tab_scroll_panel(main_tab, value="main"),
            catalog_ui.tab_scroll_panel(history_block(ViewClientState), value="history"),
        ),
        active_tab=ViewClientState.active_tab,
        on_tab_change=ViewClientState.set_active_tab,
        delete_dialog=delete_dialog,
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Клієнти/Перегляд",
            rx.cond(
                ViewClientState.get_user_actions.contains(Action.CLIENT_DELETE),
                controls.button_secondary(
                    "Видалити",
                    color_scheme="red",
                    on_click=ViewClientState.open_delete_dialog,
                ),
            ),
            rx.cond(
                ViewClientState.get_user_actions.contains(Action.CLIENT_EDIT),
                controls.button_primary("Редагувати", on_click=ViewClientState.on_click_edit),
            ),
            left=controls.button_back(routes.CATALOG_CLIENTS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewClientState.in_process, height="100%"),
        scroll=False,
    )
