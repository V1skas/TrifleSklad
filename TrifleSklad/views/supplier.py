import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.movement.list_components import pagination, sortable_column_header
from TrifleSklad.services.catalog_dto import SupplierAdmissionRow, SupplierRow
from TrifleSklad.states.catalog_inspector_mixin import resize_catalog_table_event
from TrifleSklad.states.supplier import (
    AddSupplierState,
    EditSupplierState,
    ListSupplierState,
    ViewSupplierState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper, titled_section

_SUPPLIER_CHIPS = [
    ("all", "Усі"),
    ("active", "Активні"),
    ("no_admissions", "Без постачань"),
]


def _table_row(item: SupplierRow) -> rx.Component:
    is_selected = ListSupplierState.is_drawer_open & (ListSupplierState.selected_id == item.id)
    return rx.table.row(
        rx.table.row_header_cell(
            catalog_ui.truncated_text(item.title, max_width="18rem", weight="medium"),
            align="left",
        ),
        rx.table.cell(
            rx.text(
                rx.cond(item.edrpou != "", item.edrpou, "—"),
                size="2",
                color=rx.cond(item.edrpou != "", rx.color("gray", 12), rx.color("gray", 9)),
            ),
            white_space="nowrap",
        ),
        rx.cond(
            ~ListSupplierState.is_drawer_open,
            rx.table.cell(
                catalog_ui.truncated_text(
                    rx.cond(item.contact_person != "", item.contact_person, "—"),
                    max_width="14rem",
                )
            ),
        ),
        rx.table.cell(
            rx.badge(item.admissions_count.to_string(), variant="soft", color_scheme="blue", size="1")
        ),
        rx.table.cell(rx.text(item.total_sum_label, size="2", weight="medium"), white_space="nowrap"),
        rx.cond(
            ~ListSupplierState.is_drawer_open,
            rx.table.cell(rx.text(item.last_date, size="2"), white_space="nowrap"),
        ),
        rx.table.cell(
            rx.cond(
                ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_VIEW),
                rx.tooltip(
                    rx.icon_button(
                        rx.icon("external-link", size=14),
                        variant="ghost",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            ListSupplierState.open_view_360(item.id),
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
        on_click=ListSupplierState.open_row_drawer(item.id),
        cursor="pointer",
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                sortable_column_header("Постачальник", "title", ListSupplierState, align="left"),
                sortable_column_header("ЄДРПОУ", "edrpou", ListSupplierState),
                rx.cond(
                    ~ListSupplierState.is_drawer_open,
                    sortable_column_header("Контактна особа", "contact_person", ListSupplierState),
                ),
                sortable_column_header("Постачань", "admissions_count", ListSupplierState),
                sortable_column_header("Сума", "total_sum", ListSupplierState),
                rx.cond(
                    ~ListSupplierState.is_drawer_open,
                    sortable_column_header("Останнє", "last_date", ListSupplierState),
                ),
                rx.table.column_header_cell("", width="1%"),
                align="center",
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListSupplierState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def _drawer_admission_row(row: SupplierAdmissionRow) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.text(f"#{row.id} • {row.date}", size="2", weight="bold"),
                rx.spacer(),
                rx.badge(row.total_cost_label, variant="soft", color_scheme="blue", size="1"),
                align="center",
                width="100%",
            ),
            rx.hstack(
                rx.text(f"Накладна: {row.invoice_number}", size="1", color="gray"),
                rx.spacer(),
                rx.badge(row.status_label, variant="soft", color_scheme="gray", size="1"),
                align="center",
                width="100%",
            ),
            rx.text(f"{row.payment_type} • {row.nds_label}", size="1", color="gray"),
            rx.text(row.items_summary, size="1", color=rx.color("gray", 11)),
            spacing="1",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        size="1",
        width="100%",
        cursor=rx.cond(ListSupplierState.can_view_admissions, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
        on_click=ListSupplierState.open_admission_from_drawer(row.url),
    )


def _supplier_drawer() -> rx.Component:
    header_actions = rx.hstack(
        rx.cond(
            ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_VIEW),
            rx.button(
                rx.icon("maximize-2", size=13),
                "Картка 360°",
                variant="soft",
                size="1",
                type="button",
                on_click=ListSupplierState.open_view_360(ListSupplierState.selected_id),
            ),
        ),
        rx.cond(
            ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_EDIT),
            rx.button(
                rx.icon("pencil", size=13),
                "Редагувати",
                variant="soft",
                size="1",
                type="button",
                on_click=ListSupplierState.open_edit_form(ListSupplierState.selected_id),
            ),
        ),
        rx.cond(
            ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_DELETE),
            rx.icon_button(
                rx.icon("trash-2", size=13),
                variant="soft",
                color_scheme="red",
                size="1",
                type="button",
                on_click=ListSupplierState.request_delete_selected,
            ),
        ),
        wrap="wrap",
        spacing="2",
        width="100%",
    )

    admissions_tab = rx.cond(
        ListSupplierState.drawer_admissions.length() > 0,
        rx.vstack(
            rx.foreach(ListSupplierState.drawer_admissions, _drawer_admission_row),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        catalog_ui.empty_state(
            "Постачання відсутні",
            "За цим постачальником ще не оформлювались накладні постачання.",
            icon_name="truck",
        ),
    )

    details_tab = rx.data_list.root(
        catalog_ui.copyable_value_row("ЄДРПОУ", ListSupplierState.drawer_edrpou),
        catalog_ui.copyable_value_row("Контактна особа", ListSupplierState.drawer_contact_person),
        catalog_ui.copyable_value_row("Телефон", ListSupplierState.drawer_contact_phone),
        catalog_ui.copyable_value_row("Email", ListSupplierState.drawer_email),
        catalog_ui.copyable_value_row("Адреса", ListSupplierState.drawer_address),
        catalog_ui.data_row("Опис", ListSupplierState.drawer_description),
        width="100%",
    )

    tabs_root = rx.tabs.root(
        rx.tabs.list(
            rx.tabs.trigger("Постачання", value="admissions"),
            rx.tabs.trigger("Реквізити", value="details"),
            rx.cond(
                ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_HISTORY),
                rx.tabs.trigger("Історія", value="history"),
            ),
            margin_bottom="0.75rem",
        ),
        rx.tabs.content(admissions_tab, value="admissions"),
        rx.tabs.content(details_tab, value="details"),
        rx.tabs.content(history_block(ListSupplierState), value="history"),
        value=ListSupplierState.active_drawer_tab,
        on_change=ListSupplierState.set_drawer_tab,
        width="100%",
    )

    return catalog_ui.inspector_drawer(
        eyebrow="Постачальник",
        title=ListSupplierState.drawer_title,
        subtitle=ListSupplierState.drawer_subtitle,
        header_actions=header_actions,
        tabs_root=tabs_root,
        on_close=ListSupplierState.close_drawer,
        loading=ListSupplierState.drawer_loading,
    )


def list_page_content() -> rx.Component:
    main_block = catalog_ui.paginated_table_shell(
        rx.cond(
            ListSupplierState.has_items,
            _table(),
            catalog_ui.empty_state(
                "Постачальників не знайдено",
                "Спробуйте змінити рядок пошуку або фільтр-чіп.",
                icon_name="truck",
                action_label="Скинути фільтри",
                on_action=ListSupplierState.reset_all_filters,
            ),
        ),
        pagination(ListSupplierState),
        resize_catalog_table_event(ListSupplierState.apply_viewport_page_size),
    )

    return rx.vstack(
        rx.box(
            catalog_ui.search_and_chips_bar(
                search_value=ListSupplierState.search_str,
                on_search=ListSupplierState.set_search_str,
                placeholder="Пошук за назвою, ЄДРПОУ, контактною особою або телефоном…",
                chips=_SUPPLIER_CHIPS,
                active_chip=ListSupplierState.chip_filter,
                on_chip=ListSupplierState.set_chip_filter,
                show_reset=ListSupplierState.has_active_filters,
                on_reset=ListSupplierState.reset_all_filters,
            ),
            flex_shrink="0",
            width="100%",
        ),
        catalog_ui.split_workspace(
            main_block,
            _supplier_drawer(),
            ListSupplierState.is_drawer_open,
        ),
        catalog_ui.safe_delete_dialog(
            is_open=ListSupplierState.delete_dialog_open,
            on_open_change=ListSupplierState.set_delete_dialog_open,
            title="Видалення постачальника",
            item_name=ListSupplierState.delete_target_title,
            can_delete=ListSupplierState.delete_allowed,
            blocked_reason=ListSupplierState.delete_blocked_reason,
            on_confirm=ListSupplierState.confirm_delete,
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
            "Постачальники",
            rx.cond(
                ListSupplierState.get_user_actions.contains(Action.SUPPLIERS_CREATE),
                controls.button_primary("Створити", on_click=ListSupplierState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListSupplierState.in_progress, height="100%"),
        on_mount=ListSupplierState.on_load,
        scroll=False,
    )


def _form_fields(state) -> rx.Component:
    return rx.grid(
        titled_section(
            "Основні реквізити",
            rx.text("*Назва", weight="medium", size="2"),
            controls.input_field(
                value=state.title,
                on_change=state.set_title,
                placeholder="Назва",
                width="100%",
            ),
            rx.text("ЄДРПОУ", weight="medium", size="2"),
            controls.input_field(
                value=state.edrpou,
                on_change=state.set_edrpou,
                placeholder="ЄДРПОУ",
                width="100%",
            ),
            rx.text("Адреса", weight="medium", size="2"),
            controls.input_field(
                value=state.address,
                on_change=state.set_address,
                placeholder="Адреса",
                width="100%",
            ),
        ),
        titled_section(
            "Контакти та примітки",
            rx.text("Контактна особа", weight="medium", size="2"),
            controls.input_field(
                value=state.contact_person,
                on_change=state.set_contact_person,
                placeholder="ПІБ",
                width="100%",
            ),
            rx.text("Контактний телефон", weight="medium", size="2"),
            controls.input_field(
                value=state.contact_phone,
                on_change=state.set_contact_phone,
                placeholder="Телефон",
                width="100%",
            ),
            rx.text("Email", weight="medium", size="2"),
            controls.input_field(
                value=state.email,
                on_change=state.set_email,
                placeholder="Email",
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
        columns=rx.breakpoints(initial="1", md="2"),
        spacing="4",
        align_items="stretch",
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Постачальники/Додавання",
            controls.button_primary("Зберегти", on_click=AddSupplierState.on_save),
            left=controls.button_back(routes.CATALOG_SUPPLIERS, label="Скасувати"),
            width="100%",
        ),
        _form_fields(AddSupplierState),
        on_mount=AddSupplierState.on_load,
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Постачальники/Редагування",
            controls.button_primary("Зберегти", on_click=EditSupplierState.on_save),
            left=controls.button_back(routes.CATALOG_SUPPLIERS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(_form_fields(EditSupplierState), loading=EditSupplierState.in_process, height="100%"),
    )


def _view_admission_row(row: SupplierAdmissionRow) -> rx.Component:
    return rx.table.row(
        rx.table.row_header_cell(row.id.to_string(), width="1%", white_space="nowrap"),
        rx.table.cell(row.date, white_space="nowrap"),
        rx.table.cell(row.invoice_number),
        rx.table.cell(row.payment_type),
        rx.table.cell(row.nds_label),
        rx.table.cell(rx.text(row.total_cost_label, weight="medium"), white_space="nowrap"),
        rx.table.cell(row.items_summary),
        rx.table.cell(row.status_label),
        align="center",
        on_click=rx.cond(
            ViewSupplierState.can_view_admissions,
            rx.redirect(row.url),
            rx.noop(),
        ),
        cursor=rx.cond(ViewSupplierState.can_view_admissions, "pointer", "default"),
        _hover=catalog_ui.ROW_HOVER_STYLE,
    )


def view_page_content() -> rx.Component:
    stat_strip = catalog_ui.summary_stat_strip(
        catalog_ui.stat_card(
            "Активних постачань",
            ViewSupplierState.stat_admissions_count.to_string(),
            icon_name="truck",
        ),
        catalog_ui.stat_card(
            "Загальна сума",
            ViewSupplierState.stat_total_sum_label,
            icon_name="credit-card",
            color_scheme="grass",
        ),
        catalog_ui.stat_card(
            "Останнє постачання",
            ViewSupplierState.stat_last_date,
            icon_name="layers",
        ),
    )

    admissions_tab = rx.cond(
        ViewSupplierState.admission_rows.length() > 0,
        rx.vstack(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        catalog_ui.table_sortable_header("№", "admissions", "id", ViewSupplierState, width="1%"),
                        catalog_ui.table_sortable_header("Дата", "admissions", "date", ViewSupplierState),
                        catalog_ui.table_sortable_header("Накладна", "admissions", "invoice_number", ViewSupplierState),
                        catalog_ui.table_sortable_header("Оплата", "admissions", "payment_type", ViewSupplierState),
                        catalog_ui.table_sortable_header("ПДВ", "admissions", "nds", ViewSupplierState),
                        catalog_ui.table_sortable_header("Сума", "admissions", "total_cost", ViewSupplierState),
                        catalog_ui.table_sortable_header("Склад позицій", "admissions", "items_count", ViewSupplierState),
                        catalog_ui.table_sortable_header("Статус", "admissions", "status", ViewSupplierState),
                        align="center",
                    ),
                    background_color=rx.color("accent", 9),
                ),
                rx.table.body(rx.foreach(ViewSupplierState.admission_rows, _view_admission_row)),
                variant="surface",
                width="100%",
            ),
            catalog_ui.load_more_button(
                ViewSupplierState.admissions_has_more,
                ViewSupplierState.load_more_admissions,
            ),
            spacing="2",
            width="100%",
        ),
        catalog_ui.empty_state(
            "Постачання відсутні",
            "За цим постачальником не зареєстровано накладних.",
            icon_name="truck",
        ),
    )

    details_tab = titled_section(
        "Реквізити та контакти",
        rx.data_list.root(
            catalog_ui.data_row("Назва", ViewSupplierState.title),
            catalog_ui.copyable_value_row("ЄДРПОУ", ViewSupplierState.edrpou),
            catalog_ui.copyable_value_row("Контактна особа", ViewSupplierState.contact_person),
            catalog_ui.copyable_value_row("Контактний телефон", ViewSupplierState.contact_phone),
            catalog_ui.copyable_value_row("Email", ViewSupplierState.email),
            catalog_ui.copyable_value_row("Адреса", ViewSupplierState.address),
            catalog_ui.data_row("Опис", ViewSupplierState.description),
            width="100%",
        ),
    )

    hero_card = rx.card(
        rx.vstack(
            rx.text("Постачальник", size="2", color="gray"),
            rx.heading(ViewSupplierState.title, size="6", weight="bold"),
            spacing="1",
            align="start",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )

    tabs_list = rx.tabs.list(
        rx.tabs.trigger("Постачання", value="admissions"),
        rx.tabs.trigger("Реквізити", value="details"),
        rx.cond(
            ViewSupplierState.get_user_actions.contains(Action.SUPPLIERS_HISTORY),
            rx.tabs.trigger("Історія змін", value="history"),
        ),
        margin_bottom="0.75rem",
    )

    delete_dialog = catalog_ui.safe_delete_dialog(
        is_open=ViewSupplierState.delete_dialog_open,
        on_open_change=ViewSupplierState.set_delete_dialog_open,
        title="Видалення постачальника",
        item_name=ViewSupplierState.title,
        can_delete=ViewSupplierState.delete_allowed,
        blocked_reason=ViewSupplierState.delete_blocked_reason,
        on_confirm=ViewSupplierState.on_click_delete,
    )

    return catalog_ui.view_360_shell(
        hero_card=hero_card,
        stat_strip=stat_strip,
        tabs_list=tabs_list,
        tab_panels=(
            catalog_ui.tab_scroll_panel(admissions_tab, value="admissions"),
            catalog_ui.tab_scroll_panel(details_tab, value="details"),
            catalog_ui.tab_scroll_panel(history_block(ViewSupplierState), value="history"),
        ),
        active_tab=ViewSupplierState.active_tab,
        on_tab_change=ViewSupplierState.set_active_tab,
        delete_dialog=delete_dialog,
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Постачальники/Перегляд",
            rx.cond(
                ViewSupplierState.get_user_actions.contains(Action.SUPPLIERS_DELETE),
                controls.button_secondary(
                    "Видалити",
                    color_scheme="red",
                    on_click=ViewSupplierState.open_delete_dialog,
                ),
            ),
            rx.cond(
                ViewSupplierState.get_user_actions.contains(Action.SUPPLIERS_EDIT),
                controls.button_primary("Редагувати", on_click=ViewSupplierState.on_click_edit),
            ),
            left=controls.button_back(routes.CATALOG_SUPPLIERS, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(view_page_content(), loading=ViewSupplierState.in_process, height="100%"),
        scroll=False,
    )
