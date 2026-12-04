"""Сторінки операції «Оприбуткування поза постачанням» (TS-55)."""

from typing import Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType
from TrifleSklad.movement.inline_creator_components import (
    create_lookup_button,
    nds_rate_create_dialog,
    owner_create_dialog,
    payment_type_create_dialog,
    storage_create_dialog,
    supplier_create_dialog,
)
from TrifleSklad.movement.list_components import (
    filter_button,
    filter_card,
    filter_select,
    pagination,
    sortable_column_header,
)
from TrifleSklad.states.admission import (
    MovementProductCatalogAddEditFormState,
)
from TrifleSklad.states.posting import (
    AddPostingState,
    EditPostingState,
    ListPostingState,
    ViewPostingState,
)
from TrifleSklad.views.admission import (
    _movement_product_catalog_add_edit_form,
    _movement_product_catalog_detailed_view_form,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls, full_edit
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import field_row, header_subpage, page_wrapper, titled_section


def _products_catalog_dialog(state_cls) -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Інформація про товар"),
            rx.tabs.root(
                rx.tabs.content(
                    _movement_product_catalog_add_edit_form(),
                    value=state_cls.ProductCatalogDialogPages.EDIT,
                    width="100%",
                    height="100%",
                ),
                rx.tabs.content(
                    _movement_product_catalog_detailed_view_form(),
                    value=state_cls.ProductCatalogDialogPages.VIEW,
                    width="100%",
                    height="100%",
                ),
                default_value=state_cls.ProductCatalogDialogPages.EMPTY,
                value=state_cls.product_catalog_dialog_page,
            ),
            rx.cond(
                state_cls.is_product_dialog_view_mode,
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Видалити",
                        color_scheme="red",
                        on_click=state_cls.on_close_product_catalog_dialog,
                    ),
                    controls.dialog_confirm_button(
                        "Редагувати",
                        on_click=state_cls.edit_product_catalog_dialog,
                    ),
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        on_click=state_cls.on_close_product_catalog_dialog
                    ),
                    controls.dialog_confirm_button(
                        "Зберегти",
                        disabled=MovementProductCatalogAddEditFormState.has_errors,
                        on_click=state_cls.on_save_product_catalog_dialog,
                    ),
                ),
            ),
            width="30em",
        ),
        open=state_cls.is_open_product_catalog_dialog,
        on_open_change=state_cls.on_close_product_catalog_dialog,
    )


def _view_products_catalog_table() -> rx.Component:
    return rx.vstack(
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("Товар", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("К-сть одиниць", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Залишок", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Ціна за од.", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Сума", color=rx.color("accent", 2)),
                ),
                background_color=rx.color("accent", 9),
            ),
            rx.table.body(
                rx.foreach(
                    ViewPostingState.item_movement_products_catalog_list,
                    lambda item: rx.table.row(
                        rx.table.cell(item[1].product.title),
                        rx.table.cell(item[5]),
                        rx.table.cell(item[4]),
                        rx.table.cell(item[2]),
                        rx.table.cell(item[3]),
                        on_click=ViewPostingState.on_change_dialog_open(item[0]),
                        cursor="pointer",
                        _hover={"background_color": rx.color("accent", 3)},
                    ),
                ),
                height="100%",
                width="100%",
            ),
            variant="surface",
            height="100%",
            width="100%",
        ),
        width="100%",
    )


def _add_products_catalog_table() -> rx.Component:
    return rx.vstack(
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("Товар", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("К-сть одиниць", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Залишок", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Ціна за од.", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Сума", color=rx.color("accent", 2)),
                ),
                background_color=rx.color("accent", 9),
            ),
            rx.table.body(
                rx.foreach(
                    AddPostingState.item_movement_products_catalog_list,
                    lambda item: rx.table.row(
                        rx.table.cell(item[1].product.title),
                        rx.table.cell(item[5]),
                        rx.table.cell(item[4]),
                        rx.table.cell(item[2]),
                        rx.table.cell(item[3]),
                        on_click=AddPostingState.view_product_catalog_dialog(item[0]),
                        cursor="pointer",
                        _hover={"background_color": rx.color("accent", 3)},
                    ),
                ),
                height="100%",
                width="100%",
            ),
            variant="surface",
            height="100%",
            width="100%",
        ),
        width="100%",
    )


def _edit_products_catalog_table() -> rx.Component:
    return rx.vstack(
        rx.table.root(
            rx.table.header(
                rx.table.row(
                    rx.table.column_header_cell("Товар", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("К-сть одиниць", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Залишок", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Ціна за од.", color=rx.color("accent", 2)),
                    rx.table.column_header_cell("Сума", color=rx.color("accent", 2)),
                    rx.cond(
                        EditPostingState.can_edit_full,
                        rx.table.column_header_cell(
                            "Дії", color=rx.color("accent", 2), width="1%", white_space="nowrap"
                        ),
                    ),
                ),
                background_color=rx.color("accent", 9),
            ),
            rx.table.body(
                rx.foreach(
                    EditPostingState.item_movement_products_catalog_list,
                    lambda item: rx.table.row(
                        rx.table.cell(item[1].product.title),
                        rx.table.cell(item[5]),
                        rx.table.cell(item[4]),
                        rx.table.cell(item[2]),
                        rx.table.cell(item[3]),
                        rx.cond(
                            EditPostingState.can_edit_full,
                            rx.table.cell(
                                rx.hstack(
                                    rx.icon_button(
                                        rx.icon("pencil", size=14),
                                        type="button",
                                        variant="soft",
                                        size="1",
                                        on_click=EditPostingState.edit_product_catalog_dialog_from_row(
                                            item[0]
                                        ).stop_propagation,
                                    ),
                                    rx.icon_button(
                                        rx.icon("trash-2", size=14),
                                        type="button",
                                        variant="soft",
                                        color_scheme="red",
                                        size="1",
                                        on_click=EditPostingState.delete_product_catalog_row(
                                            item[0]
                                        ).stop_propagation,
                                    ),
                                    spacing="1",
                                ),
                                width="1%",
                                white_space="nowrap",
                            ),
                        ),
                        on_click=EditPostingState.view_product_catalog_dialog(item[0]),
                        cursor="pointer",
                        _hover={"background_color": rx.color("accent", 3)},
                    ),
                ),
                height="100%",
                width="100%",
            ),
            variant="surface",
            height="100%",
            width="100%",
        ),
        width="100%",
    )


def _cancel_conflict_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Видалення неможливе"),
            rx.dialog.description(
                "Товар із цього оприбуткування бере участь у наведених нижче рухах. "
                "Спочатку скасуйте пізніші рухи."
            ),
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        rx.table.column_header_cell("№"),
                        rx.table.column_header_cell("Тип"),
                        rx.table.column_header_cell("Дата"),
                        rx.table.column_header_cell("Статус"),
                    ),
                ),
                rx.table.body(
                    rx.foreach(
                        ViewPostingState.cancel_conflict_rows,
                        lambda row: rx.table.row(
                            rx.table.cell(row[0]),
                            rx.table.cell(row[1]),
                            rx.table.cell(row[2]),
                            rx.table.cell(row[3]),
                            on_click=ViewPostingState.open_conflict_movement(row[4]),
                            cursor="pointer",
                            _hover={"background_color": rx.color("accent", 3)},
                        ),
                    ),
                ),
                variant="surface",
                width="100%",
                margin_top="1em",
            ),
            rx.flex(
                rx.dialog.close(
                    rx.button(
                        "Закрити",
                        on_click=ViewPostingState.set_cancel_conflict_dialog_open(False),
                    ),
                ),
                justify="end",
                margin_top="1em",
            ),
            max_width="42em",
        ),
        open=ViewPostingState.is_cancel_conflict_dialog_open,
        on_open_change=ViewPostingState.set_cancel_conflict_dialog_open,
    )


def view_page_content() -> rx.Component:
    return rx.vstack(
        titled_section(
            "Загальна інформація",
            field_row("Дата", ViewPostingState.item.movement.date),
            field_row("Постачальник", ViewPostingState.supplier_title),
            field_row("Одержувач", ViewPostingState.destination_owner_title),
            field_row("Склад", ViewPostingState.destination_storage_title),
            field_row("Статус", ViewPostingState.item_status),
            field_row("Коментар", ViewPostingState.item.movement.comment),
        ),
        titled_section(
            "Товари",
            _view_products_catalog_table(),
            rx.dialog.root(
                rx.dialog.content(
                    controls.dialog_heading("Інформація про товар"),
                    _movement_product_catalog_detailed_view_form(),
                    width="30em",
                ),
                open=ViewPostingState.dialog_open,
                on_open_change=ViewPostingState.close_dialog,
            ),
        ),
        titled_section(
            "Фінанси",
            field_row("Сума без ПДВ", ViewPostingState.subtotal_display),
            field_row("Ставка ПДВ", ViewPostingState.nds_rate_title),
            field_row("Сума ПДВ", ViewPostingState.nds_amount_display),
            field_row("Разом з ПДВ", ViewPostingState.total_display),
            field_row("ПДВ включений у ціну", rx.cond(ViewPostingState.item.flag_nds, "Так", "Ні")),
            field_row("Спосіб оплати", ViewPostingState.payment_type_title),
            field_row("Номер накладної оплати", ViewPostingState.invoice_number),
            field_row("Курс долара", ViewPostingState.item.dollar_rate),
        ),
        history_block(ViewPostingState),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Оприбуткування/Перегляд",
            rx.cond(
                ViewPostingState.get_user_actions.contains(Action.POSTINGS_DELETE),
                controls.cancel_with_reason(
                    open=ViewPostingState.is_cancel_reason_dialog_open,
                    on_open_change=ViewPostingState.set_cancel_reason_dialog_open,
                    value=ViewPostingState.cancel_reason,
                    on_change=ViewPostingState.on_change_cancel_reason,
                    on_open_trigger=ViewPostingState.open_cancel_reason_dialog,
                    on_confirm=ViewPostingState.confirm_cancel,
                    title="Підтвердження видалення",
                    trigger_label="Видалити",
                    description="Ви впевнені, що бажаєте видалити цей запис? Цю дію не можна буде скасувати.",
                ),
            ),
            rx.cond(
                ViewPostingState.get_user_actions.contains(Action.POSTINGS_EDIT),
                controls.button_primary("Редагувати", on_click=ViewPostingState.on_click_edit),
            ),
            left=controls.button_back(routes.MOVEMENT_POSTINGS, label="Повернутись"),
            width="100%",
        ),
        rx.fragment(
            rx.skeleton(view_page_content(), loading=ViewPostingState.in_process, height="100%"),
            _cancel_conflict_dialog(),
        ),
    )


def _table_row(item: Tuple[int, int, str, str, str, str, str, str, str, str]) -> rx.Component:
    return rx.table.row(
        rx.table.cell(rx.text(item[1]), width="1%", white_space="nowrap"),
        rx.table.row_header_cell(
            rx.text(item[2], white_space="nowrap"),
            align="left",
            white_space="nowrap",
        ),
        rx.table.cell(rx.text(item[3])),
        rx.table.cell(rx.text(item[4])),
        rx.table.cell(rx.text(item[5])),
        rx.table.cell(rx.text(item[6]), white_space="nowrap"),
        rx.table.cell(rx.text(item[7]), white_space="nowrap"),
        rx.table.cell(rx.text(item[8]), white_space="nowrap"),
        rx.table.cell(rx.text(item[9]), white_space="nowrap"),
        on_click=rx.redirect(f"{routes.MOVEMENT_POSTINGS_VIEW_ID}{item[1]}"),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 3)},
    )


def _header(label: str, column: str, **props) -> rx.Component:
    return sortable_column_header(label, column, ListPostingState, **props)


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                _header("№", "id", width="1%", white_space="nowrap"),
                _header("Дата", "date", white_space="nowrap"),
                _header("Постачальник", "supplier"),
                _header("Склад", "storage"),
                _header("Одержувач", "owner"),
                _header("Тип платежу", "payment_type", white_space="nowrap"),
                _header("Сума", "total_cost", white_space="nowrap"),
                _header("ПДВ", "flag_nds", white_space="nowrap"),
                _header("Статус", "status", white_space="nowrap"),
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListPostingState.get_items, _table_row)),
        variant="surface",
        width="100%",
    )


def list_page_content() -> rx.Component:
    return rx.vstack(
        rx.cond(ListPostingState.has_items, _table(), controls.empty_placeholder()),
        pagination(ListPostingState),
        spacing="3",
        width="100%",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Оприбуткування",
            filter_button(ListPostingState),
            rx.cond(
                ListPostingState.get_user_actions.contains(Action.POSTINGS_CREATE),
                controls.button_primary("Створити", on_click=ListPostingState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListPostingState.in_progress, height="100%"),
        filter_panel=filter_card(
            ListPostingState,
            filter_select(
                "Постачальник",
                ListPostingState.filter_supplier,
                ListPostingState.list_suppliers,
                ListPostingState.on_change_filter_supplier,
            ),
            filter_select(
                "Склад призначення",
                ListPostingState.filter_destination_storage,
                ListPostingState.list_warehouses,
                ListPostingState.on_change_filter_destination_storage,
            ),
            filter_select(
                "Власник призначення",
                ListPostingState.filter_destination_owner,
                ListPostingState.list_owners,
                ListPostingState.on_change_filter_destination_owner,
            ),
        ),
        on_mount=ListPostingState.on_load,
    )


def _add_form() -> rx.Component:
    return rx.vstack(
        titled_section(
            "Загальна інформація",
            rx.text("*Дата:", weight="medium"),
            controls.input_field(
                type="date",
                required=True,
                default_value=AddPostingState.item.movement.date,
                width="100%",
                on_change=AddPostingState.on_change_date,
            ),
            rx.text("Постачальник:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Не вказано", width="100%"),
                rx.select.content(
                    rx.foreach(
                        AddPostingState.list_suppliers,
                        lambda supplier: rx.select.item(supplier[0], value=supplier[1]),
                    ),
                    width="100%",
                ),
                value=AddPostingState.id_supplier,
                on_change=AddPostingState.on_change_id_supplier,
            ),
            create_lookup_button(
                Action.SUPPLIERS_CREATE,
                "Створити постачальника",
                AddPostingState.open_supplier_create,
            ),
            supplier_create_dialog(AddPostingState),
            rx.text("*Склад:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.vstack(
                        controls.search_field(
                            placeholder="Введіть назву для пошуку",
                            width="100%",
                            value=AddPostingState.search_name_destination_storage,
                            on_change=AddPostingState.on_change_search_name_destination_storage,
                        ),
                        rx.foreach(
                            AddPostingState.list_storages,
                            lambda storage: rx.select.item(storage[0], value=storage[1], width="100%"),
                        ),
                        width="100%",
                    ),
                    width="100%",
                ),
                required=True,
                value=AddPostingState.id_destination_storage,
                on_change=AddPostingState.on_change_id_destination_storage,
            ),
            create_lookup_button(
                Action.STORAGE_CREATE,
                "Створити склад",
                AddPostingState.open_storage_create(StorageType.WAREHOUSE, "destination", False),
            ),
            storage_create_dialog(AddPostingState),
            rx.text("*Одержувач:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        AddPostingState.list_owners,
                        lambda owner: rx.select.item(owner[0], value=owner[1]),
                    ),
                    width="100%",
                ),
                required=True,
                value=AddPostingState.id_destination_owner,
                on_change=AddPostingState.on_change_id_destination_owner,
            ),
            create_lookup_button(
                Action.OWNERS_CREATE,
                "Створити власника",
                AddPostingState.open_owner_create(""),
            ),
            owner_create_dialog(AddPostingState),
            rx.text("*Статус:", weight="medium"),
            rx.select(
                AddPostingState.editable_statuses,
                placeholder="Оберіть зі списку",
                required=True,
                value=AddPostingState.status,
                on_change=AddPostingState.on_change_status,
            ),
            rx.text("Коментар:", weight="medium"),
            controls.text_area_field(
                value=AddPostingState.item.movement.comment,
                on_change=AddPostingState.on_change_comment,
                width="100%",
            ),
        ),
        titled_section(
            "Товари",
            rx.text("*Товари з каталогу:", weight="medium"),
            _products_catalog_dialog(AddPostingState),
            rx.cond(
                AddPostingState.has_item_movement_products_catalog,
                _add_products_catalog_table(),
                rx.center(rx.text("Нічого не обрано", color="gray"), width="100%", size="3"),
            ),
            rx.button("Додати", on_click=AddPostingState.add_product_catalog_dialog_open),
        ),
        titled_section(
            "Фінанси",
            rx.text("Спосіб оплати:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Не вказано", width="100%"),
                rx.select.content(
                    rx.foreach(
                        AddPostingState.list_payment_types,
                        lambda payment_type: rx.select.item(payment_type[0], value=payment_type[1]),
                    ),
                    width="100%",
                ),
                value=AddPostingState.id_payment_type,
                on_change=AddPostingState.on_change_id_payment_type,
            ),
            create_lookup_button(
                Action.PAYMENT_TYPE_CREATE,
                "Створити тип оплати",
                AddPostingState.open_payment_type_create,
            ),
            payment_type_create_dialog(AddPostingState),
            rx.text("Номер накладної оплати:", weight="medium"),
            controls.input_field(
                value=AddPostingState.invoice_number,
                on_change=AddPostingState.on_change_invoice_number,
            ),
            rx.text("Ставка ПДВ:", weight="medium"),
            rx.hstack(
                rx.select.root(
                    rx.select.trigger(placeholder="Без ПДВ", flex="1", min_width="0"),
                    rx.select.content(
                        rx.select.item("Без ПДВ", value="None"),
                        rx.foreach(
                            AddPostingState.list_nds_rates,
                            lambda nr: rx.select.item(nr[0], value=nr[1]),
                        ),
                        width="100%",
                    ),
                    value=AddPostingState.id_nds_rate,
                    on_change=AddPostingState.on_change_id_nds_rate,
                ),
                rx.button(
                    rx.icon("x", size=16),
                    type="button",
                    variant="soft",
                    color_scheme="gray",
                    title="Скинути ставку ПДВ",
                    disabled=AddPostingState.id_nds_rate == "",
                    on_click=AddPostingState.on_change_id_nds_rate(""),
                ),
                width="100%",
                align="center",
            ),
            create_lookup_button(
                Action.NDS_RATES_CREATE,
                "Створити ставку ПДВ",
                AddPostingState.open_nds_rate_create,
            ),
            nds_rate_create_dialog(AddPostingState),
            rx.hstack(
                rx.switch(
                    default_value=False,
                    value=AddPostingState.flag_nds,
                    on_change=AddPostingState.on_change_flag_nds,
                ),
                rx.text("Ціна в рядках вказана з ПДВ"),
            ),
            rx.vstack(
                rx.hstack(rx.text("Сума без ПДВ:"), rx.text(AddPostingState.subtotal_display)),
                rx.hstack(rx.text("Сума ПДВ:"), rx.text(AddPostingState.nds_amount_display)),
                rx.hstack(rx.text("Разом з ПДВ:"), rx.text(AddPostingState.total_display)),
                width="100%",
            ),
            rx.hstack(
                rx.text("Курс долара:"),
                controls.input_field(
                    value=AddPostingState.dollar_rate,
                    on_change=AddPostingState.on_change_dollar_rate,
                ),
            ),
        ),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Оприбуткування/Додавання",
            controls.button_secondary(
                "Зберегти і продовжити", on_click=AddPostingState.add_one(True)
            ),
            controls.button_primary("Зберегти", on_click=AddPostingState.add_one(False)),
            left=controls.button_back(routes.MOVEMENT_POSTINGS, label="Скасувати"),
            width="100%",
        ),
        _add_form(),
        on_mount=AddPostingState.on_load,
    )


def _edit_form() -> rx.Component:
    return rx.vstack(
        full_edit.full_edit_notice(EditPostingState),
        full_edit.save_reason_dialog(EditPostingState),
        titled_section(
            "Загальна інформація",
            rx.text("*Дата:", weight="medium"),
            controls.input_field(
                type="date",
                required=True,
                default_value=EditPostingState.item.movement.date,
                disabled=EditPostingState.is_view_only_edit,
                on_change=EditPostingState.on_change_date,
                width="100%",
            ),
            rx.text("Постачальник:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Не вказано", width="100%"),
                rx.select.content(
                    rx.foreach(
                        EditPostingState.list_suppliers,
                        lambda supplier: rx.select.item(supplier[0], value=supplier[1]),
                    ),
                    width="100%",
                ),
                disabled=EditPostingState.is_view_only_edit,
                value=EditPostingState.id_supplier,
                default_value=EditPostingState.id_supplier,
                on_change=EditPostingState.on_change_id_supplier,
            ),
            rx.text("*Склад:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.vstack(
                        controls.search_field(
                            placeholder="Введіть назву для пошуку",
                            width="100%",
                            value=EditPostingState.search_name_destination_storage,
                            on_change=EditPostingState.on_change_search_name_destination_storage,
                        ),
                        rx.foreach(
                            EditPostingState.list_storages,
                            lambda storage: rx.select.item(storage[0], value=storage[1], width="100%"),
                        ),
                        width="100%",
                    ),
                    width="100%",
                ),
                required=True,
                disabled=EditPostingState.is_view_only_edit,
                value=EditPostingState.id_destination_storage,
                default_value=EditPostingState.id_destination_storage,
                on_change=EditPostingState.on_change_id_destination_storage,
            ),
            rx.text("*Одержувач:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        EditPostingState.list_owners,
                        lambda owner: rx.select.item(owner[0], value=owner[1]),
                    ),
                    width="100%",
                ),
                required=True,
                disabled=EditPostingState.is_view_only_edit,
                value=EditPostingState.id_destination_owner,
                on_change=EditPostingState.on_change_id_destination_owner,
            ),
            rx.hstack(
                rx.text("*Статус:"),
                rx.select(
                    EditPostingState.editable_statuses,
                    placeholder="Оберіть зі списку",
                    required=True,
                    value=EditPostingState.status,
                    on_change=EditPostingState.on_change_status,
                ),
            ),
            rx.text("Коментар:", weight="medium"),
            controls.text_area_field(
                value=EditPostingState.item.movement.comment,
                on_change=EditPostingState.on_change_comment,
                width="100%",
            ),
        ),
        titled_section(
            "Товари",
            rx.text("*Товари з каталогу:", weight="medium"),
            _products_catalog_dialog(EditPostingState),
            rx.cond(
                EditPostingState.can_edit_full,
                rx.hstack(
                    rx.spacer(),
                    rx.button(
                        "Додати позицію",
                        type="button",
                        variant="soft",
                        size="2",
                        on_click=EditPostingState.add_product_catalog_dialog_open,
                    ),
                    width="100%",
                ),
            ),
            rx.cond(
                EditPostingState.has_item_movement_products_catalog,
                _edit_products_catalog_table(),
                rx.center(rx.text("Нічого не обрано", color="gray"), width="100%", size="3"),
            ),
        ),
        titled_section(
            "Фінанси",
            rx.text("Спосіб оплати:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Не вказано", width="100%"),
                rx.select.content(
                    rx.foreach(
                        EditPostingState.list_payment_types,
                        lambda payment_type: rx.select.item(payment_type[0], value=payment_type[1]),
                    ),
                    width="100%",
                ),
                disabled=EditPostingState.is_view_only_edit,
                value=EditPostingState.id_payment_type,
                on_change=EditPostingState.on_change_id_payment_type,
            ),
            rx.text("Номер накладної оплати:", weight="medium"),
            controls.input_field(
                value=EditPostingState.invoice_number,
                on_change=EditPostingState.on_change_invoice_number,
            ),
            rx.text("Ставка ПДВ:", weight="medium"),
            rx.hstack(
                rx.select.root(
                    rx.select.trigger(placeholder="Без ПДВ", flex="1", min_width="0"),
                    rx.select.content(
                        rx.select.item("Без ПДВ", value="None"),
                        rx.foreach(
                            EditPostingState.list_nds_rates,
                            lambda nr: rx.select.item(nr[0], value=nr[1]),
                        ),
                        width="100%",
                    ),
                    value=EditPostingState.id_nds_rate,
                    on_change=EditPostingState.on_change_id_nds_rate,
                ),
                rx.button(
                    rx.icon("x", size=16),
                    type="button",
                    variant="soft",
                    color_scheme="gray",
                    title="Скинути ставку ПДВ",
                    disabled=EditPostingState.id_nds_rate == "",
                    on_click=EditPostingState.on_change_id_nds_rate(""),
                ),
                width="100%",
                align="center",
            ),
            rx.hstack(
                rx.switch(
                    default_value=False,
                    disabled=EditPostingState.is_view_only_edit,
                    value=EditPostingState.flag_nds,
                    on_change=EditPostingState.on_change_flag_nds,
                ),
                rx.text("Ціна в рядках вказана з ПДВ"),
            ),
            rx.vstack(
                rx.hstack(rx.text("Сума без ПДВ:"), rx.text(EditPostingState.subtotal_display)),
                rx.hstack(rx.text("Сума ПДВ:"), rx.text(EditPostingState.nds_amount_display)),
                rx.hstack(rx.text("Разом з ПДВ:"), rx.text(EditPostingState.total_display)),
                width="100%",
            ),
            rx.hstack(
                rx.text("Курс долара:"),
                controls.input_field(
                    disabled=EditPostingState.is_view_only_edit,
                    value=EditPostingState.dollar_rate,
                    on_change=EditPostingState.on_change_dollar_rate,
                ),
            ),
        ),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Оприбуткування/Редагування",
            controls.button_primary("Зберегти", on_click=EditPostingState.open_save_dialog),
            left=controls.button_back(routes.MOVEMENT_POSTINGS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(_edit_form(), loading=EditPostingState.in_process, height="100%"),
    )
