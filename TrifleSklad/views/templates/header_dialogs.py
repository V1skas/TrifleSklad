from typing import Tuple

import reflex as rx

from TrifleSklad.declared.changelog import CHANGELOG, ChangeGroup, ReleaseEntry
from TrifleSklad.states.app import AppState
from TrifleSklad.states.header_dialogs import HeaderDialogsState
from TrifleSklad.views.templates import controls

_HEADER_ICON_HOVER = {
    "color": rx.color("accent", 12),
    "transition": "all 0.1s ease-in-out",
    "border_bottom": f"4px solid {rx.color('accent', 9)}",
}


def _header_icon_button(*children, **prop) -> rx.Component:
    prop.setdefault("variant", "ghost")
    prop.setdefault("color", rx.color("accent", 11))
    prop.setdefault("border_radius", "0")
    prop.setdefault("size", "4")
    prop.setdefault("height", "100%")
    prop.setdefault("aspect_ratio", "1 / 1")
    prop.setdefault("padding", "0")
    prop.setdefault("margin", "0")
    prop.setdefault("display", "inline-flex")
    prop.setdefault("align_items", "center")
    prop.setdefault("justify_content", "center")
    prop.setdefault("flex_shrink", "0")
    prop.setdefault("type", "button")
    prop.setdefault("_hover", _HEADER_ICON_HOVER)
    return rx.button(*children, **prop)


def changelog_button() -> rx.Component:
    return rx.tooltip(
        _header_icon_button(
            rx.box(
                rx.icon("history", size=20),
                rx.cond(
                    HeaderDialogsState.has_unread_changelog,
                    rx.box(
                        position="absolute",
                        top="-2px",
                        right="-2px",
                        width="8px",
                        height="8px",
                        border_radius="9999px",
                        background_color=rx.color("red", 9),
                    ),
                ),
                position="relative",
                display="inline-flex",
                align_items="center",
                justify_content="center",
            ),
            on_click=HeaderDialogsState.open_changelog,
        ),
        content="Історія оновлень",
    )


def feedback_button() -> rx.Component:
    return rx.cond(
        AppState.feedback_available,
        rx.tooltip(
            _header_icon_button(
                rx.icon("message-square-text", size=20),
                on_click=HeaderDialogsState.open_feedback,
            ),
            content="Зворотний зв'язок",
        ),
    )


def _change_list(items: Tuple[str, ...]) -> rx.Component:
    return rx.vstack(
        *[
            rx.hstack(
                rx.text("•", weight="bold", color=rx.color("accent", 9)),
                rx.text(item, size="2"),
                spacing="2",
                align="start",
                width="100%",
            )
            for item in items
        ],
        spacing="1",
        align="stretch",
        width="100%",
    )


def _change_group_block(group: ChangeGroup) -> rx.Component:
    return rx.vstack(
        rx.text(group.title, size="2", weight="bold", color=rx.color("accent", 11)),
        _change_list(group.items),
        spacing="1",
        align="stretch",
        width="100%",
    )


def _release_card(entry: ReleaseEntry) -> rx.Component:
    blocks = [_change_group_block(group) for group in entry.groups]
    if entry.changes:
        blocks.append(_change_list(entry.changes))
    return rx.box(
        rx.vstack(
            rx.hstack(
                rx.badge(f"v{entry.version}", color_scheme="blue", variant="soft", size="2"),
                rx.text(entry.date, size="2", color_scheme="gray"),
                align="center",
                spacing="2",
            ),
            rx.vstack(
                *blocks,
                spacing="2",
                align="stretch",
                width="100%",
            ),
            spacing="2",
            align="stretch",
            width="100%",
        ),
        padding="0.75rem 1rem",
        border_radius="0.5rem",
        border=f"1px solid {rx.color('accent', 5)}",
        background_color=rx.color("accent", 2),
        width="100%",
    )


def changelog_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Історія оновлень"),
            rx.vstack(
                rx.box(
                    rx.vstack(
                        *[_release_card(entry) for entry in CHANGELOG],
                        spacing="3",
                        align="stretch",
                        width="100%",
                    ),
                    max_height="60vh",
                    overflow_y="auto",
                    padding_right="0.5em",
                    width="100%",
                ),
                controls.dialog_footer(
                    controls.dialog_confirm_button(
                        "Закрити",
                        on_click=HeaderDialogsState.close_changelog,
                    ),
                ),
                spacing="3",
                width="100%",
            ),
            max_width="42rem",
            width="90vw",
        ),
        open=HeaderDialogsState.is_changelog_open,
        on_open_change=HeaderDialogsState.set_changelog_open,
    )


def feedback_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Зворотний зв'язок"),
            rx.vstack(
                rx.text(
                    "Опишіть Ваше запитання, пропозицію або зауваження:",
                    size="2",
                    color_scheme="gray",
                ),
                controls.text_area_field(
                    value=HeaderDialogsState.feedback_text,
                    on_change=HeaderDialogsState.set_feedback_text,
                    placeholder="Введіть повідомлення...",
                    rows="5",
                    disabled=HeaderDialogsState.is_sending_feedback,
                    width="100%",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Скасувати",
                        on_click=HeaderDialogsState.close_feedback,
                        disabled=HeaderDialogsState.is_sending_feedback,
                    ),
                    controls.dialog_confirm_button(
                        "Відправити",
                        on_click=HeaderDialogsState.send_feedback,
                        loading=HeaderDialogsState.is_sending_feedback,
                    ),
                ),
                spacing="3",
                width="100%",
            ),
            max_width="34rem",
            width="90vw",
        ),
        open=HeaderDialogsState.is_feedback_open,
        on_open_change=HeaderDialogsState.set_feedback_open,
    )
