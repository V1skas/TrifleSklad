import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import CatalogMovementRow, ClientDeviceRow, ClientRow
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
            rx.text(item.title, weight="medium", size="2"),
            align="left",
        ),
        rx.cond(
            ~ListClientState.is_drawer_open,
            rx.table.cell(
                rx.text(
                    rx.cond(item.address != "", item.address, "—"),
                    size="2",
                    color=rx.cond(item.address != "", rx.color("gray", 12), rx.color("gray", 9)),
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
        rx.table.cell(rx.text(item.responsible_fio, size="2")),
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
        background_color=rx.cond(is_selected, rx.color("accent", 3), "transparent"),
        on_click=ListClientState.open_row_drawer(item.id),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 2)},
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
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListClientState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def _drawer_device_row(row: ClientDeviceRow) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.cond(
                    ListClientState.can_view_products,
                    rx.link(
                        rx.text(row.catalog_title, size="2", weight="medium"),
                        href=row.product_url,
                    ),
                    rx.text(row.catalog_title, size="2", weight="medium"),
                ),
                rx.spacer(),
                rx.badge(row.remain_label, variant="soft", color_scheme="blue", size="1"),
                align="center",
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
                    rx.link(rx.text("Видача →", size="1"), href=row.movement_url),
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
    )


def _drawer_issue_row(row: CatalogMovementRow) -> rx.Component:
    return rx.link(
        rx.card(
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
            _hover={"background_color": rx.color("accent", 2)},
        ),
        href=row.url,
        underline="none",
        width="100%",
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
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ListClientState.insp_units_search,
            on_change=ListClientState.set_insp_units_search,
            placeholder="Пошук за обладнанням, SN…",
            width="100%",
        ),
        rx.cond(
            ListClientState.insp_devices.length() > 0,
            rx.vstack(
                rx.foreach(ListClientState.insp_devices, _drawer_device_row),
                catalog_ui.load_more_button(
                    ListClientState.insp_units_has_more,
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
    main_block = rx.vstack(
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
        spacing="3",
        width="100%",
    )

    return rx.vstack(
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
        align="stretch",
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


def _view_device_row(row: ClientDeviceRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(
            rx.cond(
                ViewClientState.can_view_products,
                rx.link(row.catalog_title, href=row.product_url),
                rx.text(row.catalog_title),
            ),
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
                rx.link(row.contract_number, href=row.movement_url),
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
    )


def _view_issue_row(row: CatalogMovementRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(rx.badge(row.type_label, variant="soft", color_scheme="blue", size="1")),
        rx.table.cell(row.date, white_space="nowrap"),
        rx.table.cell(row.route),
        rx.table.cell(row.status_label),
        on_click=rx.redirect(row.url),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 2)},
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

    devices_tab = rx.vstack(
        controls.search_field(
            rx.input.slot(rx.icon("search", size=14)),
            value=ViewClientState.insp_units_search,
            on_change=ViewClientState.set_insp_units_search,
            placeholder="Пошук за обладнанням, SN, власником…",
            width="100%",
        ),
        rx.cond(
            ViewClientState.insp_devices.length() > 0,
            rx.vstack(
                rx.table.root(
                    rx.table.header(
                        rx.table.row(
                            rx.table.column_header_cell("Обладнання", align="left", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("Серійний номер", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("К-сть / залишок", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("Договір", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("Адреса монтажу", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("Власник", color=rx.color("accent", 2)),
                            rx.table.column_header_cell("Облік", color=rx.color("accent", 2)),
                        ),
                        background_color=rx.color("accent", 9),
                    ),
                    rx.table.body(rx.foreach(ViewClientState.insp_devices, _view_device_row)),
                    variant="surface",
                    width="100%",
                ),
                catalog_ui.load_more_button(
                    ViewClientState.insp_units_has_more,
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
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    issues_tab = rx.cond(
        ViewClientState.insp_movements.length() > 0,
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("№", color=rx.color("accent", 2), width="1%"),
                    rx.table.column_header_cell("Тип", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Дата", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Маршрут", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Статус", color=rx.color("accent", 2)),
                ),
                background_color=rx.color("accent", 9),
            ),
            rx.table.body(rx.foreach(ViewClientState.insp_movements, _view_issue_row)),
            variant="surface",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Видач не знайдено",
            "За цим клієнтом ще не оформлювались видачі чи повернення.",
            icon_name="arrow-left-right",
        ),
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

    return rx.vstack(
        rx.card(
            rx.vstack(
                rx.text("Клієнт", size="2", color="gray"),
                rx.heading(ViewClientState.title, size="6", weight="bold"),
                spacing="1",
                align="start",
                width="100%",
            ),
            variant="surface",
            width="100%",
        ),
        stat_strip,
        rx.tabs.root(
            rx.tabs.list(
                rx.tabs.trigger("Пристрої", value="devices"),
                rx.tabs.trigger("Видачі", value="issues"),
                rx.tabs.trigger("Основне", value="main"),
                rx.cond(
                    ViewClientState.get_user_actions.contains(Action.CLIENT_HISTORY),
                    rx.tabs.trigger("Історія змін", value="history"),
                ),
                margin_bottom="0.75rem",
            ),
            rx.tabs.content(devices_tab, value="devices"),
            rx.tabs.content(issues_tab, value="issues"),
            rx.tabs.content(main_tab, value="main"),
            rx.tabs.content(history_block(ViewClientState), value="history"),
            value=ViewClientState.active_tab,
            on_change=ViewClientState.set_active_tab,
            width="100%",
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ViewClientState.delete_dialog_open,
            on_open_change=ViewClientState.set_delete_dialog_open,
            title="Видалення клієнта",
            item_name=ViewClientState.title,
            can_delete=ViewClientState.delete_allowed,
            blocked_reason=ViewClientState.delete_blocked_reason,
            on_confirm=ViewClientState.on_click_delete,
        ),
        spacing="4",
        align="stretch",
        width="100%",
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
    )
