import reflex as rx

from TrifleSklad import routes
from TrifleSklad.services.catalog_dto import (
    AttentionProductRow,
    CatalogSearchGroup,
    CatalogSearchHit,
    CatalogSectionCard,
)
from TrifleSklad.states.catalog_hub import CatalogHubState
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.layouts import header_subpage, page_wrapper

_SEARCH_EXAMPLES = ("Кабель", "Роутер", "Склад", "SN-")


def _search_hit_row(hit: CatalogSearchHit) -> rx.Component:
    return rx.link(
        rx.box(
            rx.hstack(
                rx.vstack(
                    rx.text(hit.title, size="2", weight="medium", color=rx.color("gray", 12)),
                    rx.text(hit.subtitle, size="1", color="gray"),
                    spacing="0",
                    align="start",
                    flex="1",
                    min_width="0",
                ),
                rx.badge(hit.badge, variant="soft", color_scheme="blue", size="1"),
                rx.icon("chevron-right", size=14, color=rx.color("gray", 9)),
                align="center",
                spacing="2",
                width="100%",
            ),
            padding="0.5rem 0.75rem",
            border_radius="var(--radius-2)",
            _hover={"background_color": rx.color("accent", 3)},
            width="100%",
        ),
        href=hit.url,
        underline="none",
        width="100%",
    )


def _search_group_card(group: CatalogSearchGroup) -> rx.Component:
    return rx.card(
        rx.vstack(
            rx.hstack(
                rx.icon(group.icon, size=16, color=rx.color("accent", 9)),
                rx.heading(group.label, size="3", weight="bold"),
                rx.spacer(),
                rx.link(
                    rx.text("Усі записи →", size="1", color=rx.color("accent", 11)),
                    href=group.list_url,
                    underline="hover",
                ),
                align="center",
                width="100%",
            ),
            rx.separator(size="4"),
            rx.vstack(
                rx.foreach(group.hits, _search_hit_row),
                spacing="1",
                width="100%",
                align="stretch",
            ),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        width="100%",
    )


def _attention_zero_row(item: AttentionProductRow) -> rx.Component:
    return rx.link(
        rx.box(
            rx.hstack(
                rx.vstack(
                    rx.text(item.title, size="2", weight="medium", color=rx.color("gray", 12)),
                    rx.text(item.category_title, size="1", color="gray"),
                    spacing="0",
                    align="start",
                    flex="1",
                    min_width="0",
                ),
                catalog_ui.status_badge("warning", "package-x", f"0 {item.unit}".strip()),
                align="center",
                spacing="2",
                width="100%",
            ),
            padding="0.45rem 0.65rem",
            border_radius="var(--radius-2)",
            _hover={"background_color": rx.color("amber", 3)},
            width="100%",
        ),
        href=item.url,
        underline="none",
        width="100%",
    )


def _attention_panel() -> rx.Component:
    return rx.cond(
        CatalogHubState.can_see_attention,
        rx.card(
            rx.vstack(
                rx.hstack(
                    rx.icon("circle-alert", size=18, color=rx.color("amber", 9)),
                    rx.heading("Потребують уваги", size="4", weight="bold"),
                    spacing="2",
                    align="center",
                    width="100%",
                ),
                rx.cond(
                    CatalogHubState.has_attention_items,
                    rx.vstack(
                        rx.cond(
                            CatalogHubState.has_excluded_units,
                            rx.callout.root(
                                rx.callout.icon(rx.icon("eye-off")),
                                rx.callout.text(
                                    rx.hstack(
                                        rx.text(
                                            "Поза бухгалтерським обліком: ",
                                            CatalogHubState.excluded_units_count.to_string(),
                                            " од.",
                                            size="2",
                                        ),
                                        rx.link(
                                            "Показати у каталозі →",
                                            href=f"{routes.CATALOG_PRODUCTS}?chip=excluded",
                                            size="2",
                                        ),
                                        spacing="2",
                                        wrap="wrap",
                                        align="center",
                                    )
                                ),
                                color_scheme="amber",
                                variant="soft",
                                width="100%",
                            ),
                        ),
                        rx.cond(
                            CatalogHubState.has_zero_stock,
                            rx.vstack(
                                rx.hstack(
                                    rx.text(
                                        "Позиції з нульовим залишком (",
                                        CatalogHubState.zero_stock_total.to_string(),
                                        ")",
                                        size="2",
                                        weight="medium",
                                    ),
                                    rx.spacer(),
                                    rx.link(
                                        rx.text("Відкрити фільтр →", size="1"),
                                        href=f"{routes.CATALOG_PRODUCTS}?chip=zero",
                                    ),
                                    width="100%",
                                    align="center",
                                ),
                                rx.vstack(
                                    rx.foreach(
                                        CatalogHubState.zero_stock_items,
                                        _attention_zero_row,
                                    ),
                                    spacing="1",
                                    width="100%",
                                    align="stretch",
                                ),
                                spacing="2",
                                width="100%",
                                align="stretch",
                            ),
                        ),
                        spacing="3",
                        width="100%",
                        align="stretch",
                    ),
                    catalog_ui.empty_state(
                        "Усі позиції у порядку",
                        "Немає позицій з нульовим залишком або одиниць поза обліком.",
                        icon_name="circle-check",
                    ),
                ),
                spacing="3",
                width="100%",
                align="stretch",
            ),
            variant="surface",
            width="100%",
        ),
    )


def _section_card(card: CatalogSectionCard) -> rx.Component:
    return rx.link(
        rx.card(
            rx.hstack(
                rx.badge(
                    rx.icon(card.icon, size=18),
                    variant="soft",
                    color_scheme="blue",
                    size="2",
                    radius="medium",
                    padding="0.5rem",
                ),
                rx.vstack(
                    rx.hstack(
                        rx.text(card.title, size="3", weight="bold", color=rx.color("gray", 12)),
                        rx.spacer(),
                        rx.badge(card.count.to_string(), variant="soft", color_scheme="blue", size="1"),
                        align="center",
                        width="100%",
                    ),
                    rx.text(card.description, size="1", color="gray"),
                    spacing="1",
                    align="stretch",
                    flex="1",
                    min_width="0",
                ),
                spacing="3",
                align="center",
                width="100%",
            ),
            variant="surface",
            width="100%",
            _hover={"background_color": rx.color("accent", 2)},
        ),
        href=card.url,
        underline="none",
        width="100%",
    )


def hub_content() -> rx.Component:
    search_card = rx.card(
        rx.vstack(
            rx.heading("Наскрізний пошук по каталогу", size="4", weight="bold"),
            rx.text(
                "Шукайте позиції ТМЦ, серійні номери, склади, клієнтів, номери договорів, постачальників або ЄДРПОУ.",
                size="2",
                color="gray",
            ),
            rx.hstack(
                rx.box(
                    controls.search_field(
                        rx.input.slot(rx.icon("search", size=16)),
                        value=CatalogHubState.search_query,
                        on_change=CatalogHubState.set_search_query,
                        placeholder="Введіть щонайменше 2 символи…",
                        width="100%",
                    ),
                    flex="1",
                    min_width="0",
                ),
                rx.cond(
                    CatalogHubState.search_query != "",
                    rx.button(
                        rx.icon("x", size=14),
                        "Очистити",
                        variant="soft",
                        color_scheme="gray",
                        size="2",
                        type="button",
                        on_click=CatalogHubState.clear_search,
                    ),
                ),
                spacing="2",
                align="center",
                width="100%",
            ),
            rx.flex(
                rx.text("Приклади:", size="1", color="gray"),
                *[
                    rx.button(
                        sample,
                        variant="soft",
                        color_scheme="gray",
                        size="1",
                        radius="full",
                        type="button",
                        on_click=CatalogHubState.set_search_query(sample),
                    )
                    for sample in _SEARCH_EXAMPLES
                ],
                wrap="wrap",
                spacing="2",
                align="center",
                width="100%",
            ),
            spacing="3",
            width="100%",
            align="stretch",
        ),
        variant="surface",
        width="100%",
    )

    left_column = rx.vstack(
        search_card,
        rx.cond(
            CatalogHubState.has_search_query,
            rx.cond(
                CatalogHubState.has_search_results,
                rx.vstack(
                    rx.foreach(CatalogHubState.search_groups, _search_group_card),
                    spacing="3",
                    width="100%",
                    align="stretch",
                ),
                catalog_ui.empty_state(
                    "Нічого не знайдено",
                    "Спробуйте змінити запит або уточнити серійний номер / ЄДРПОУ.",
                    icon_name="search-x",
                    action_label="Скинути пошук",
                    on_action=CatalogHubState.clear_search,
                ),
            ),
            _attention_panel(),
        ),
        spacing="3",
        width="100%",
        align="stretch",
        grid_column=rx.breakpoints(initial="span 1", lg="span 2"),
    )

    right_column = rx.vstack(
        rx.heading("Підрозділи каталогу", size="4", weight="bold"),
        rx.vstack(
            rx.foreach(CatalogHubState.section_cards, _section_card),
            spacing="2",
            width="100%",
            align="stretch",
        ),
        spacing="3",
        width="100%",
        align="stretch",
    )

    return rx.grid(
        left_column,
        right_column,
        columns=rx.breakpoints(initial="1", lg="3"),
        spacing="4",
        width="100%",
        align_items="start",
    )


@require_login
def page() -> rx.Component:
    return page_wrapper(
        header_subpage("Каталог", width="100%"),
        rx.skeleton(hub_content(), loading=CatalogHubState.in_progress, height="100%"),
        on_mount=CatalogHubState.on_load,
    )
