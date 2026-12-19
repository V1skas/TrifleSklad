from typing import Any, Iterable, List, Optional, Tuple

import reflex as rx

from TrifleSklad.declared import StorageType
from TrifleSklad.views.templates import controls


_STATUS_SCHEMES = {
    "positive": "grass",
    "warning": "amber",
    "danger": "red",
    "accent": "blue",
    "neutral": "gray",
}

ROW_HOVER_STYLE = {"background_color": rx.color("accent", 3)}
SELECTED_ROW_BG = rx.color("accent", 4)
LIST_ROW_HEIGHT = "44px"


def truncated_text(
    value,
    *,
    max_width: str = "20rem",
    weight: Any = "regular",
    size: Any = "2",
    color: Any = None,
    tooltip_text: Any = None,
) -> rx.Component:
    """Однорядковий текст з обрізанням у таблицях і опційним тултипом."""
    props: dict[str, Any] = {
        "size": size,
        "weight": weight,
        "overflow": "hidden",
        "text_overflow": "ellipsis",
        "white_space": "nowrap",
        "max_width": max_width,
        "display": "block",
    }
    if color is not None:
        props["color"] = color
    text_cmp = rx.text(value, **props)
    if tooltip_text is None:
        return text_cmp
    return rx.cond(
        tooltip_text != "",
        rx.tooltip(text_cmp, content=tooltip_text),
        text_cmp,
    )


def product_params_badges(
    uniq,
    divisible,
    no_fixed_capacity,
    capacity_label,
    capacity_unit,
    has_excluded,
) -> rx.Component:
    """Єдиний однорядковий набір бейджів облікових ознак позиції ТМЦ."""
    return rx.flex(
        rx.cond(uniq, status_badge("accent", "hash", "SN")),
        rx.cond(
            divisible,
            status_badge(
                "neutral",
                "scissors",
                rx.cond(
                    no_fixed_capacity,
                    rx.cond(
                        capacity_unit != "",
                        f"Подільний: ∞ {capacity_unit}",
                        "Подільний: ∞",
                    ),
                    rx.cond(
                        capacity_unit != "",
                        f"Подільний: {capacity_label} {capacity_unit}",
                        f"Подільний: {capacity_label}",
                    ),
                ),
            ),
        ),
        rx.cond(has_excluded, status_badge("warning", "eye-off", "Поза обліком")),
        rx.cond(
            (~uniq) & (~divisible) & (~has_excluded),
            rx.text("Стандартний", size="1", color="gray", white_space="nowrap"),
        ),
        wrap="nowrap",
        spacing="1",
        align="center",
    )


def balance_mode_switch(value, on_change) -> rx.Component:
    """Перемикач режиму перегляду залишків «Позиції | Одиниці та SN»."""
    return rx.segmented_control.root(
        rx.segmented_control.item("Позиції", value="positions"),
        rx.segmented_control.item("Одиниці та SN", value="units"),
        value=value,
        on_change=on_change,
    )


def status_badge(kind: str, icon_name: str, label, **props) -> rx.Component:
    """Бейдж статусу/ознаки, який завжди поєднує іконку та текст (a11y)."""
    scheme = _STATUS_SCHEMES.get(kind, "gray")
    props.setdefault("variant", "soft")
    props.setdefault("color_scheme", scheme)
    props.setdefault("size", "1")
    return rx.badge(
        rx.icon(icon_name, size=12),
        label,
        **props,
    )


def search_and_chips_bar(
    *,
    search_value,
    on_search,
    placeholder: str,
    chips: Iterable[Tuple[str, str]],
    active_chip,
    on_chip,
    show_reset,
    on_reset,
    right_slot: Optional[rx.Component] = None,
) -> rx.Component:
    """Постійна панель пошуку та фільтр-чіпів на базі стандартних компонентів Radix."""
    chip_buttons = [
        rx.button(
            label,
            variant=rx.cond(active_chip == key, "solid", "soft"),
            color_scheme=rx.cond(active_chip == key, "blue", "gray"),
            size="1",
            radius="full",
            type="button",
            on_click=on_chip(key),
        )
        for key, label in chips
    ]
    top_row_children: List[rx.Component] = [
        rx.box(
            controls.search_field(
                rx.input.slot(rx.icon("search", size=16)),
                value=search_value,
                on_change=on_search,
                placeholder=placeholder,
                width="100%",
            ),
            flex="1",
            min_width="14rem",
        ),
    ]
    if right_slot is not None:
        top_row_children.append(right_slot)

    return rx.card(
        rx.vstack(
            rx.flex(
                *top_row_children,
                direction=rx.breakpoints(initial="column", sm="row"),
                spacing="3",
                align="center",
                width="100%",
            ),
            rx.flex(
                *chip_buttons,
                rx.spacer(),
                rx.cond(
                    show_reset,
                    rx.button(
                        rx.icon("rotate-ccw", size=13),
                        "Скинути",
                        variant="ghost",
                        color_scheme="gray",
                        size="1",
                        type="button",
                        on_click=on_reset,
                    ),
                ),
                wrap="wrap",
                spacing="2",
                align="center",
                width="100%",
            ),
            spacing="3",
            align="stretch",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )


def split_workspace(
    main_content: rx.Component,
    drawer_content: rx.Component,
    is_drawer_open,
) -> rx.Component:
    """Адаптивний двоколонковий простір «таблиця + фіксований Split Inspector Drawer»."""
    return rx.flex(
        rx.box(
            main_content,
            flex="1",
            min_width="0",
            min_height="0",
            height="100%",
            width=rx.breakpoints(initial="100%", md="auto"),
            display="flex",
            flex_direction="column",
            overflow="hidden",
        ),
        rx.cond(
            is_drawer_open,
            rx.box(
                drawer_content,
                width=rx.breakpoints(initial="100%", md="340px", xl="380px"),
                height=rx.breakpoints(initial="auto", md="100%"),
                min_height="0",
                flex_shrink="0",
                display="flex",
                flex_direction="column",
            ),
        ),
        direction=rx.breakpoints(initial="column", md="row"),
        spacing="3",
        align="stretch",
        flex="1",
        min_height="0",
        height="100%",
        width="100%",
        overflow="hidden",
    )


def paginated_table_shell(
    table_or_empty: rx.Component,
    pagination_bar: rx.Component,
    on_resize_event,
) -> rx.Component:
    """Обгортка таблиці з динамічною пагінацією, зафіксованою внизу сторінки."""
    return rx.vstack(
        rx.window_event_listener(on_resize=on_resize_event),
        rx.box(
            table_or_empty,
            id="catalog-table-viewport",
            flex="1",
            min_height="0",
            width="100%",
            overflow_x="auto",
            overflow_y="auto",
        ),
        rx.box(pagination_bar, flex_shrink="0", width="100%"),
        spacing="2",
        align="stretch",
        flex="1",
        min_height="0",
        height="100%",
        width="100%",
    )


def tab_scroll_panel(content: rx.Component, value: str) -> rx.Component:
    """Прокручуване тіло вкладки 360°-картки без зміни display у прихованого Radix Tab."""
    return rx.tabs.content(
        rx.box(content, width="100%", padding_right="6px", padding_bottom="0.5rem"),
        value=value,
        flex="1",
        min_height="0",
        width="100%",
        overflow_y="auto",
        overflow_x="auto",
    )


def view_360_shell(
    *,
    hero_card: rx.Component,
    stat_strip: rx.Component,
    tabs_list: rx.Component,
    tab_panels: Iterable[rx.Component],
    active_tab,
    on_tab_change,
    delete_dialog: rx.Component,
) -> rx.Component:
    """Каркас 360°-картки: шапка, KPI та панель вкладок закріплені, скролиться лише вкладка."""
    return rx.vstack(
        rx.box(hero_card, flex_shrink="0", width="100%"),
        rx.box(stat_strip, flex_shrink="0", width="100%"),
        rx.tabs.root(
            rx.box(tabs_list, flex_shrink="0", width="100%"),
            *tab_panels,
            value=active_tab,
            on_change=on_tab_change,
            display="flex",
            flex_direction="column",
            flex="1",
            min_height="0",
            width="100%",
        ),
        delete_dialog,
        spacing="3",
        align="stretch",
        width="100%",
        height="100%",
        min_height="0",
        overflow="hidden",
    )


def inspector_drawer(
    *,
    eyebrow: str,
    title,
    subtitle,
    header_actions: Optional[rx.Component],
    tabs_root: rx.Component,
    on_close,
    loading=False,
) -> rx.Component:
    """Права панель інспектора об'єкта каталогу на стандартній картці Radix."""
    header_children: List[rx.Component] = [
        rx.hstack(
            rx.badge(eyebrow, variant="soft", color_scheme="blue", size="1"),
            rx.spacer(),
            rx.tooltip(
                rx.icon_button(
                    rx.icon("x", size=15),
                    variant="ghost",
                    color_scheme="gray",
                    size="1",
                    type="button",
                    on_click=on_close,
                ),
                content="Закрити панель",
            ),
            align="center",
            width="100%",
        ),
        rx.vstack(
            rx.heading(title, size="4", weight="bold", width="100%"),
            rx.cond(
                subtitle != "",
                rx.text(subtitle, size="2", color="gray", width="100%"),
            ),
            spacing="1",
            align="stretch",
            width="100%",
        ),
    ]
    if header_actions is not None:
        header_children.append(header_actions)
    header_children.append(rx.separator(size="4"))

    return rx.card(
        rx.vstack(
            rx.vstack(
                *header_children,
                spacing="2",
                align="stretch",
                width="100%",
                flex_shrink="0",
            ),
            rx.box(
                rx.skeleton(tabs_root, loading=loading, width="100%"),
                flex="1",
                min_height="0",
                width="100%",
                overflow_y="auto",
                overflow_x="hidden",
                padding_right="4px",
            ),
            spacing="3",
            align="stretch",
            width="100%",
            height="100%",
            min_height="0",
        ),
        variant="surface",
        width="100%",
        height="100%",
        min_height="0",
        display="flex",
        flex_direction="column",
    )


def empty_state(
    title: str,
    description: str,
    *,
    icon_name: str = "inbox",
    action_label: Optional[str] = None,
    on_action=None,
) -> rx.Component:
    """Інформативний порожній стан без кастомних стилів."""
    children: List[rx.Component] = [
        rx.icon(icon_name, size=28, color=rx.color("gray", 9)),
        rx.heading(title, size="3", text_align="center"),
        rx.text(description, size="2", color="gray", text_align="center"),
    ]
    if action_label and on_action is not None:
        children.append(
            rx.button(
                action_label,
                variant="soft",
                size="2",
                type="button",
                on_click=on_action,
            )
        )
    return rx.card(
        rx.center(
            rx.vstack(
                *children,
                spacing="2",
                align="center",
                padding="2rem",
            ),
            width="100%",
        ),
        variant="surface",
        width="100%",
    )


def table_sortable_header(
    label: str,
    table_key: str,
    column: str,
    state,
    **props,
) -> rx.Component:
    """Заголовок стовпця з мульти-сортуванням для таблиць 360°-карток."""
    props.setdefault("color", rx.color("accent", 2))
    props.setdefault("cursor", "pointer")
    props.setdefault("user_select", "none")
    key = f"{table_key}:{column}"
    dir_val = state.multi_sort_directions[key]
    idx_val = state.multi_sort_indices[key]
    has_multi = state.multi_sort_has_multiple[table_key]
    return rx.table.column_header_cell(
        rx.hstack(
            rx.text(label, weight="bold", white_space="nowrap"),
            rx.cond(
                dir_val,
                rx.hstack(
                    rx.cond(
                        dir_val == "asc",
                        rx.icon("arrow-up", size=14),
                        rx.icon("arrow-down", size=14),
                    ),
                    rx.cond(
                        has_multi,
                        rx.badge(idx_val.to_string(), size="1", variant="surface", radius="full"),
                    ),
                    spacing="1",
                    align="center",
                    flex_shrink="0",
                ),
                rx.icon("arrow-up-down", size=13, opacity="0.45", flex_shrink="0"),
            ),
            spacing="1",
            align="center",
            display="inline-flex",
            white_space="nowrap",
        ),
        on_click=state.toggle_table_sort(table_key, column),
        **props,
    )


def storage_types_filter_bar(state) -> rx.Component:
    """Компактний фільтр типів місць зберігання (за замовчуванням лише «Склади»)."""
    return rx.card(
        rx.flex(
            rx.text("Місця зберігання:", size="2", weight="medium", color="gray"),
            rx.checkbox(
                "Склади",
                checked=state.include_warehouse_type,
                on_change=lambda checked: state.set_storage_type_filter(StorageType.WAREHOUSE, checked),
            ),
            rx.checkbox(
                "Тех. площадки",
                checked=state.include_site_type,
                on_change=lambda checked: state.set_storage_type_filter(StorageType.TECHNICAL_SITE, checked),
            ),
            rx.checkbox(
                "Відділи",
                checked=state.include_department_type,
                on_change=lambda checked: state.set_storage_type_filter(StorageType.DEPARTMENT, checked),
            ),
            rx.checkbox(
                "Клієнти",
                checked=state.include_client_type,
                on_change=lambda checked: state.set_storage_type_filter(StorageType.CLIENT, checked),
            ),
            rx.spacer(),
            rx.hstack(
                rx.button(
                    "Усі місця",
                    variant=rx.cond(state.all_storage_types_selected, "solid", "soft"),
                    color_scheme=rx.cond(state.all_storage_types_selected, "blue", "gray"),
                    size="1",
                    type="button",
                    on_click=state.select_all_storage_types,
                ),
                rx.button(
                    "Лише склади",
                    variant=rx.cond(state.is_default_storage_types, "solid", "soft"),
                    color_scheme=rx.cond(state.is_default_storage_types, "blue", "gray"),
                    size="1",
                    type="button",
                    on_click=state.reset_storage_types_warehouse_only,
                ),
                spacing="2",
                align="center",
            ),
            wrap="wrap",
            spacing="4",
            align="center",
            width="100%",
        ),
        variant="surface",
        size="1",
        width="100%",
    )


def movement_types_filter_bar(state) -> rx.Component:
    """Компактний фільтр за типом руху для вкладок рухів у 360°-картках."""
    return rx.card(
        rx.flex(
            rx.text("Тип руху:", size="2", weight="medium", color="gray"),
            rx.foreach(
                state.view_movement_types_for_filter,
                lambda item: rx.checkbox(
                    item[1],
                    checked=item[2],
                    on_change=lambda checked: state.set_view_movement_type(item[0], checked),
                ),
            ),
            rx.spacer(),
            rx.cond(
                state.has_movement_type_filter,
                rx.button(
                    "Усі типи",
                    variant="soft",
                    color_scheme="gray",
                    size="1",
                    type="button",
                    on_click=state.reset_view_movement_types,
                ),
            ),
            wrap="wrap",
            spacing="4",
            align="center",
            width="100%",
        ),
        variant="surface",
        size="1",
        width="100%",
    )


def stat_card(
    label: str,
    value,
    *,
    icon_name: str = "box",
    color_scheme: Any = "blue",
) -> rx.Component:
    """Компактна картка ключового показника для шапки 360°-перегляду."""
    return rx.card(
        rx.hstack(
            rx.badge(
                rx.icon(icon_name, size=16),
                variant="soft",
                color_scheme=color_scheme,
                size="2",
                radius="medium",
                padding="0.45rem",
            ),
            rx.vstack(
                rx.text(label, size="1", color="gray"),
                rx.heading(value, size="4", weight="bold"),
                spacing="0",
                align="start",
                min_width="0",
            ),
            spacing="3",
            align="center",
            width="100%",
        ),
        variant="surface",
        width="100%",
    )


def summary_stat_strip(*cards: rx.Component) -> rx.Component:
    """Адаптивна смуга показників для 360°-карток."""
    return rx.grid(
        *cards,
        columns=rx.breakpoints(
            initial="1",
            sm="2",
            md="3",
            lg=str(max(1, min(5, len(cards)))),
        ),
        spacing="3",
        width="100%",
    )


def copyable_value_row(label: str, value) -> rx.Component:
    """Рядок rx.data_list з копіюванням у буфер обміну через rx.set_clipboard."""
    return rx.data_list.item(
        rx.data_list.label(label, min_width="9rem"),
        rx.data_list.value(
            rx.hstack(
                rx.cond(
                    value != "",
                    rx.text(value),
                    rx.text("—", color="gray"),
                ),
                rx.cond(
                    value != "",
                    rx.tooltip(
                        rx.icon_button(
                            rx.icon("copy", size=13),
                            variant="ghost",
                            color_scheme="gray",
                            size="1",
                            type="button",
                            on_click=[
                                rx.stop_propagation,
                                rx.set_clipboard(value),
                                rx.toast.info("Скопійовано в буфер обміну"),
                            ],
                        ),
                        content="Копіювати",
                    ),
                ),
                spacing="2",
                align="center",
            )
        ),
    )


def data_row(label: str, value) -> rx.Component:
    """Рядок rx.data_list для текстових значень без копіювання."""
    return rx.data_list.item(
        rx.data_list.label(label, min_width="9rem"),
        rx.data_list.value(value),
    )


def load_more_button(has_more, on_click, label: str = "Завантажити ще") -> rx.Component:
    return rx.cond(
        has_more,
        rx.center(
            rx.button(
                label,
                variant="soft",
                size="1",
                type="button",
                on_click=on_click,
            ),
            width="100%",
            padding_top="0.5rem",
        ),
    )


def safe_delete_dialog(
    *,
    is_open,
    on_open_change,
    title: str,
    item_name,
    can_delete,
    blocked_reason,
    on_confirm,
    confirm_label: str = "Видалити",
) -> rx.Component:
    """Діалог безпечного видалення з перевіркою блокуючих зв'язків."""
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading(title),
            rx.vstack(
                rx.cond(
                    can_delete,
                    rx.vstack(
                        rx.text("Ви збираєтесь видалити запис:", size="2", color="gray"),
                        rx.text(item_name, size="3", weight="bold"),
                        rx.callout.root(
                            rx.callout.icon(rx.icon("info")),
                            rx.callout.text(
                                "Запис буде переміщено в архів (soft-delete). Пов'язана історія рухів та аудит збережуться."
                            ),
                            color_scheme="blue",
                            variant="soft",
                        ),
                        spacing="2",
                        width="100%",
                    ),
                    rx.vstack(
                        rx.text(item_name, size="3", weight="bold"),
                        rx.callout.root(
                            rx.callout.icon(rx.icon("triangle-alert")),
                            rx.callout.text(blocked_reason),
                            color_scheme="amber",
                            variant="soft",
                        ),
                        spacing="2",
                        width="100%",
                    ),
                ),
                rx.cond(
                    can_delete,
                    controls.dialog_footer(
                        controls.dialog_cancel_button(
                            "Скасувати",
                            on_click=on_open_change(False),
                        ),
                        controls.dialog_confirm_button(
                            confirm_label,
                            color_scheme="red",
                            on_click=on_confirm,
                        ),
                    ),
                    controls.dialog_footer(
                        controls.dialog_cancel_button(
                            "Зрозуміло",
                            on_click=on_open_change(False),
                        ),
                    ),
                ),
                spacing="3",
                width="100%",
            ),
            width="30em",
            max_width="95vw",
        ),
        open=is_open,
        on_open_change=on_open_change,
    )
