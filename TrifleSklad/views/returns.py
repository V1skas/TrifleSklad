import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.declared import StorageType
from TrifleSklad.models import Movement
from TrifleSklad.movement.inline_creator_components import (
    create_lookup_button,
    storage_create_dialog,
)
from TrifleSklad.movement.list_components import (
    filter_button,
    filter_card,
    filter_select,
    pagination,
    sortable_column_header,
)
from TrifleSklad.movement.products.frontend import index as products_widget
from TrifleSklad.states.returns import (
    AddReturnsState,
    EditReturnsState,
    ListReturnsState,
    ViewReturnsState,
)
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls, full_edit
from TrifleSklad.views.templates.history import history_block
from TrifleSklad.views.templates.layouts import field_row, header_subpage, page_wrapper, titled_section


def _table_row(item: Movement) -> rx.Component:
    return rx.table.row(
        rx.table.cell(rx.text(item.id), width="1%", white_space="nowrap"),
        rx.table.row_header_cell(
            rx.text(item.date, white_space="nowrap"),
            align="left",
            white_space="nowrap",
        ),
        rx.table.cell(rx.text(item.incoming_storage.title)),
        rx.table.cell(rx.text(item.destination_storage.title)),
        rx.table.cell(rx.text(ListReturnsState.get_movement_statuses[item.status]), white_space="nowrap"),
        on_click=rx.redirect(f"{routes.MOVEMENT_RETURNS_VIEW_ID}{item.id}"),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 3)},
    )


def _header(label: str, column: str, **props) -> rx.Component:
    return sortable_column_header(
        label,
        column,
        ListReturnsState,
        **props,
    )


def _table() -> rx.Component:
    return rx.table.root(
        rx.table.header(
            rx.table.row(
                _header("№", "id", width="1%", white_space="nowrap"),
                _header("Дата", "date", white_space="nowrap"),
                _header("Звідки", "incoming_storage"),
                _header("Склад призначення", "destination_storage"),
                _header("Статус", "status", white_space="nowrap"),
            ),
            background_color=rx.color("accent", 9),
        ),
        rx.table.body(rx.foreach(ListReturnsState.items, _table_row)),
        variant="surface",
        width="100%",
    )


def list_page_content() -> rx.Component:
    return rx.vstack(
        rx.cond(ListReturnsState.has_items, _table(), controls.empty_placeholder()),
        pagination(ListReturnsState),
        spacing="3",
        width="100%",
    )


@require_login
def list_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Повернення",
            filter_button(ListReturnsState),
            rx.cond(
                ListReturnsState.get_user_actions.contains(Action.RETURNS_CREATE),
                controls.button_primary("Створити", on_click=ListReturnsState.on_click_add),
            ),
            width="100%",
        ),
        rx.skeleton(list_page_content(), loading=ListReturnsState.in_progress, height="100%"),
        filter_panel=filter_card(
            ListReturnsState,
            filter_select(
                "Об'єкт відправлення",
                ListReturnsState.filter_incoming_storage,
                ListReturnsState.list_sites,
                ListReturnsState.on_change_filter_incoming_storage,
            ),
            filter_select(
                "Склад призначення",
                ListReturnsState.filter_destination_storage,
                ListReturnsState.list_warehouses,
                ListReturnsState.on_change_filter_destination_storage,
            ),
        ),
        on_mount=ListReturnsState.on_load,
    )


def _add_form() -> rx.Component:
    return rx.vstack(
        titled_section(
            "Загальна інформація",
            rx.text("*Дата:", weight="medium"),
            controls.input_field(
                value=AddReturnsState.current_date,
                on_change=AddReturnsState.on_change_date,
                type="date",
                required=True,
                width="100%",
            ),
            rx.text("*Звідки (площадка/відділ/клієнт):", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        AddReturnsState.list_source_storages,
                        lambda storage: rx.select.item(storage[0], value=storage[1]),
                    ),
                    width="100%",
                ),
                required=True,
                value=AddReturnsState.id_incoming_storage,
                on_change=AddReturnsState.on_change_id_incoming_storage,
            ),
            create_lookup_button(
                Action.STORAGE_CREATE,
                "Створити площадку/відділ/клієнта",
                AddReturnsState.open_storage_create(StorageType.TECHNICAL_SITE, "incoming", True),
            ),
            rx.text("*Склад призначення:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        AddReturnsState.list_destination_storages,
                        lambda storage: rx.select.item(storage[0], value=storage[1]),
                    ),
                    width="100%",
                ),
                required=True,
                value=AddReturnsState.id_destination_storage,
                on_change=AddReturnsState.on_change_id_destination_storage,
            ),
            create_lookup_button(
                Action.STORAGE_CREATE,
                "Створити склад",
                AddReturnsState.open_storage_create(StorageType.WAREHOUSE, "destination", False),
            ),
            storage_create_dialog(AddReturnsState),
            rx.text("*Статус:", weight="medium"),
            rx.select(
                AddReturnsState.editable_statuses,
                placeholder="Оберіть зі списку",
                required=True,
                value=AddReturnsState.status,
                on_change=AddReturnsState.on_change_status,
            ),
            rx.text("Коментар:", weight="medium"),
            controls.text_area_field(value=AddReturnsState.comment, on_change=AddReturnsState.on_change_comment, width="100%"),
        ),
        titled_section("Товари", products_widget(width="100%")),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def add_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Повернення/Додавання",
            controls.button_secondary("Зберегти і продовжити", on_click=AddReturnsState.add_one(True)),
            controls.button_primary("Зберегти", on_click=AddReturnsState.add_one(False)),
            left=controls.button_back(routes.MOVEMENT_RETURNS, label="Скасувати"),
            width="100%",
        ),
        _add_form(),
        on_mount=AddReturnsState.on_load,
    )


def _edit_form() -> rx.Component:
    return rx.vstack(
        full_edit.full_edit_notice(EditReturnsState),
        full_edit.save_reason_dialog(EditReturnsState),
        titled_section(
            "Загальна інформація",
            rx.text("*Дата:", weight="medium"),
            controls.input_field(value=EditReturnsState.item.date, type="date", required=True, disabled=True, width="100%"),
            rx.text("*Звідки (площадка/відділ/клієнт):", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        EditReturnsState.list_source_storages,
                        lambda storage: rx.select.item(storage[0], value=storage[1], width="100%"),
                    ),
                    width="100%",
                ),
                required=True,
                disabled=EditReturnsState.is_view_only_edit,
                value=EditReturnsState.id_incoming_storage,
                on_change=EditReturnsState.on_change_id_incoming_storage,
            ),
            rx.text("*Склад призначення:", weight="medium"),
            rx.select.root(
                rx.select.trigger(placeholder="Оберіть зі списку", width="100%"),
                rx.select.content(
                    rx.foreach(
                        EditReturnsState.list_destination_storages,
                        lambda storage: rx.select.item(storage[0], value=storage[1], width="100%"),
                    ),
                    width="100%",
                ),
                required=True,
                disabled=EditReturnsState.is_view_only_edit,
                value=EditReturnsState.id_destination_storage,
                on_change=EditReturnsState.on_change_id_destination_storage,
            ),
            rx.text("*Статус:", weight="medium"),
            rx.select(
                EditReturnsState.editable_statuses,
                placeholder="Оберіть зі списку",
                required=True,
                value=EditReturnsState.status,
                on_change=EditReturnsState.on_change_status,
            ),
            rx.text("Коментар:", weight="medium"),
            controls.text_area_field(value=EditReturnsState.item.comment, on_change=EditReturnsState.on_change_comment, width="100%"),
        ),
        titled_section("Товари", products_widget(width="100%")),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def edit_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Повернення/Редагування",
            controls.button_primary("Зберегти", on_click=EditReturnsState.open_save_dialog),
            left=controls.button_back(routes.MOVEMENT_RETURNS, label="Скасувати"),
            width="100%",
        ),
        rx.skeleton(_edit_form(), loading=EditReturnsState.in_process, height="100%"),
    )


def _cancel_conflict_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Скасування неможливе"),
            rx.dialog.description(
                "Товар із цього повернення бере участь у наведених нижче рухах. "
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
                        ViewReturnsState.cancel_conflict_rows,
                        lambda row: rx.table.row(
                            rx.table.cell(row[0]),
                            rx.table.cell(row[1]),
                            rx.table.cell(row[2]),
                            rx.table.cell(row[3]),
                            on_click=ViewReturnsState.open_conflict_movement(row[4]),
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
                    rx.button("Закрити", on_click=ViewReturnsState.set_cancel_conflict_dialog_open(False)),
                ),
                justify="end",
                margin_top="1em",
            ),
            max_width="42em",
        ),
        open=ViewReturnsState.is_cancel_conflict_dialog_open,
        on_open_change=ViewReturnsState.set_cancel_conflict_dialog_open,
    )


def view_page_content() -> rx.Component:
    return rx.vstack(
        titled_section(
            "Загальна інформація",
            field_row("Дата", ViewReturnsState.item.date),
            field_row("Звідки (площадка/відділ/клієнт)", ViewReturnsState.item.incoming_storage.title),
            field_row("Склад призначення", ViewReturnsState.item.destination_storage.title),
            field_row("Статус", ViewReturnsState.item_status),
            field_row("Коментар", ViewReturnsState.item.comment),
        ),
        titled_section("Товари", products_widget(width="100%")),
        history_block(ViewReturnsState),
        spacing="3",
        align="stretch",
        width="100%",
    )


@require_login
def view_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Повернення/Перегляд",
            rx.cond(
                ViewReturnsState.get_user_actions.contains(Action.RETURNS_DELETE)
                & (ViewReturnsState.current_is_canceled == False),
                controls.cancel_with_reason(
                    open=ViewReturnsState.is_cancel_reason_dialog_open,
                    on_open_change=ViewReturnsState.set_cancel_reason_dialog_open,
                    value=ViewReturnsState.cancel_reason,
                    on_change=ViewReturnsState.on_change_cancel_reason,
                    on_open_trigger=ViewReturnsState.open_cancel_reason_dialog,
                    on_confirm=ViewReturnsState.confirm_cancel,
                    title="Підтвердження скасування",
                    trigger_label="Скасувати",
                    description="Скасувати це повернення? Товар буде повернено на попереднє місце.",
                ),
            ),
            rx.cond(
                ViewReturnsState.get_user_actions.contains(Action.RETURNS_EDIT)
                & (ViewReturnsState.current_is_canceled == False),
                controls.button_primary("Редагувати", on_click=ViewReturnsState.on_click_edit),
            ),
            left=controls.button_back(routes.MOVEMENT_RETURNS, label="Повернутись"),
            width="100%",
        ),
        rx.fragment(
            rx.skeleton(view_page_content(), loading=ViewReturnsState.in_process, height="100%"),
            _cancel_conflict_dialog(),
        ),
    )
