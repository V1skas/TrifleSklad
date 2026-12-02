from typing import Any, Iterable, List, Optional, Tuple

import reflex as rx

from TrifleSklad.views.templates import controls


_STATUS_SCHEMES = {
    "positive": "grass",
    "warning": "amber",
    "danger": "red",
    "accent": "blue",
    "neutral": "gray",
}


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
    """Адаптивний двоколонковий простір «таблиця + Split Inspector Drawer»."""
    return rx.flex(
        rx.box(main_content, flex="1", min_width="0", width="100%"),
        rx.cond(
            is_drawer_open,
            rx.box(
                drawer_content,
                width=rx.breakpoints(initial="100%", lg="380px"),
                flex_shrink="0",
            ),
        ),
        direction=rx.breakpoints(initial="column", lg="row"),
        spacing="3",
        align="start",
        width="100%",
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
            *header_children,
            rx.skeleton(
                rx.scroll_area(
                    tabs_root,
                    scrollbars="vertical",
                    type="auto",
                    max_height="calc(100vh - 20rem)",
                    width="100%",
                ),
                loading=loading,
                width="100%",
            ),
            spacing="3",
            align="stretch",
            width="100%",
        ),
        variant="surface",
        width="100%",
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
        columns=rx.breakpoints(initial="1", sm="2", lg=str(max(1, min(4, len(cards))))),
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
