import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.services.catalog_dto import CategoryTreeNode
from TrifleSklad.states.app import AppState
from TrifleSklad.states.catalog_sidebar import NONE, CatalogSidebarState
from TrifleSklad.views.templates import catalog_ui, controls
from TrifleSklad.views.templates.history import history_block


def _nav_item(
    label: str,
    icon_name: str,
    url: str,
    *,
    count_var=None,
    required_action=None,
    active_cond=None,
    indent: bool = False,
) -> rx.Component:
    if active_cond is None:
        active_cond = CatalogSidebarState.current_path.startswith(url)

    bg_scale = 5 if indent else 3
    hover_bg_scale = 6 if indent else 4

    row_children = [
        rx.icon(icon_name, size=15, flex_shrink="0"),
        rx.text(
            label,
            size="2",
            weight="medium",
            overflow="hidden",
            text_overflow="ellipsis",
            white_space="nowrap",
            flex="1",
            min_width="0",
        ),
    ]
    if count_var is not None:
        row_children.append(
            rx.badge(
                count_var.to_string(),
                variant="soft",
                color_scheme="blue",
                size="1",
                flex_shrink="0",
            )
        )

    rendered = rx.link(
        rx.box(
            rx.hstack(
                *row_children,
                spacing="2",
                align="center",
                width="100%",
                min_width="0",
            ),
            padding=f"0.55em 0.75em 0.55em {'1.6em' if indent else '0.75em'}",
            color=rx.cond(active_cond, rx.color("accent", 12), rx.color("accent", 11)),
            background_color=rx.cond(
                active_cond,
                rx.color("accent", hover_bg_scale),
                rx.color("accent", bg_scale),
            ),
            border_left=rx.cond(
                active_cond,
                f"4px solid {rx.color('accent', 9)}",
                "4px solid transparent",
            ),
            _hover={
                "color": rx.color("accent", 12),
                "background_color": rx.color("accent", hover_bg_scale),
                "border_left": f"4px solid {rx.color('accent', 9)}",
            },
            transition="all 0.1s ease-in-out",
            width="100%",
        ),
        href=url,
        width="100%",
        underline="none",
    )
    if required_action is None:
        return rendered
    return rx.cond(
        CatalogSidebarState.get_user_actions.contains(required_action),
        rendered,
        rx.fragment(),
    )


def _category_tree_row(node: CategoryTreeNode) -> rx.Component:
    is_active = (CatalogSidebarState.current_path == routes.CATALOG_PRODUCTS) & (
        CatalogSidebarState.active_category_id == node.id_str
    )
    is_collapsed = CatalogSidebarState.collapsed_cat_ids.contains(node.id)

    return rx.box(
        rx.hstack(
            rx.cond(
                node.has_children,
                rx.icon_button(
                    rx.icon(
                        "chevron-right",
                        size=13,
                        transform=rx.cond(is_collapsed, "rotate(0deg)", "rotate(90deg)"),
                        transition="transform 0.12s ease",
                    ),
                    variant="ghost",
                    color_scheme="gray",
                    size="1",
                    type="button",
                    on_click=[
                        rx.stop_propagation,
                        CatalogSidebarState.toggle_category_collapse(node.id),
                    ],
                ),
                rx.box(width="18px", flex_shrink="0"),
            ),
            rx.tooltip(
                rx.text(
                    node.title,
                    size="1",
                    weight=rx.cond(is_active, "bold", "regular"),
                    color=rx.cond(is_active, rx.color("accent", 12), rx.color("gray", 12)),
                    overflow="hidden",
                    text_overflow="ellipsis",
                    white_space="nowrap",
                    flex="1",
                    min_width="0",
                ),
                content=node.full_path,
            ),
            rx.badge(
                node.subtree_products_count.to_string(),
                variant="soft",
                color_scheme=rx.cond(is_active, "blue", "gray"),
                size="1",
                flex_shrink="0",
            ),
            rx.cond(
                CatalogSidebarState.can_manage_categories,
                rx.tooltip(
                    rx.icon_button(
                        rx.icon("pencil", size=12),
                        variant="ghost",
                        color_scheme="gray",
                        size="1",
                        type="button",
                        on_click=[
                            rx.stop_propagation,
                            CatalogSidebarState.open_edit_category(node.id),
                        ],
                    ),
                    content="Налаштувати категорію",
                ),
            ),
            spacing="1",
            align="center",
            width="100%",
            min_width="0",
        ),
        padding_left=node.indent_px,
        padding_right="0.5em",
        padding_y="0.3em",
        cursor="pointer",
        background_color=rx.cond(is_active, rx.color("accent", 4), "transparent"),
        border_left=rx.cond(
            is_active,
            f"3px solid {rx.color('accent', 9)}",
            "3px solid transparent",
        ),
        _hover={"background_color": rx.color("accent", 3)},
        on_click=CatalogSidebarState.select_category(node.id_str),
        width="100%",
    )


def _products_with_tree_block() -> rx.Component:
    on_products_page = CatalogSidebarState.current_path.startswith(routes.CATALOG_PRODUCTS)
    all_active = (CatalogSidebarState.current_path == routes.CATALOG_PRODUCTS) & (
        CatalogSidebarState.active_category_id == "all"
    )
    can_see_block = CatalogSidebarState.get_user_actions.contains(
        Action.PRODUCTS_LIST
    ) | CatalogSidebarState.get_user_actions.contains(Action.CATEGORIES_LIST)

    header_row = rx.box(
        rx.hstack(
            rx.link(
                rx.hstack(
                    rx.icon("package", size=15, flex_shrink="0"),
                    rx.text(
                        "Каталог ТМЦ",
                        size="2",
                        weight="medium",
                        overflow="hidden",
                        text_overflow="ellipsis",
                        white_space="nowrap",
                        flex="1",
                        min_width="0",
                    ),
                    rx.badge(
                        CatalogSidebarState.products_count.to_string(),
                        variant="soft",
                        color_scheme="blue",
                        size="1",
                        flex_shrink="0",
                    ),
                    spacing="2",
                    align="center",
                    width="100%",
                    min_width="0",
                ),
                href=routes.CATALOG_PRODUCTS,
                flex="1",
                min_width="0",
                underline="none",
                color="inherit",
            ),
            rx.icon_button(
                rx.icon(
                    "chevron-right",
                    size=14,
                    transform=rx.cond(
                        CatalogSidebarState.catalog_tree_open,
                        "rotate(90deg)",
                        "rotate(0deg)",
                    ),
                    transition="transform 0.15s ease",
                ),
                variant="ghost",
                color_scheme="blue",
                size="1",
                type="button",
                on_click=CatalogSidebarState.toggle_catalog_tree,
            ),
            spacing="1",
            align="center",
            width="100%",
            min_width="0",
        ),
        padding="0.55em 0.5em 0.55em 0.75em",
        color=rx.cond(on_products_page, rx.color("accent", 12), rx.color("accent", 11)),
        background_color=rx.cond(
            on_products_page,
            rx.color("accent", 4),
            rx.color("accent", 3),
        ),
        border_left=rx.cond(
            on_products_page,
            f"4px solid {rx.color('accent', 9)}",
            "4px solid transparent",
        ),
        _hover={"background_color": rx.color("accent", 4)},
        width="100%",
    )

    tree_box = rx.cond(
        CatalogSidebarState.catalog_tree_open,
        rx.vstack(
            rx.box(
                rx.hstack(
                    rx.icon("layers", size=13, color=rx.color("accent", 10)),
                    rx.text(
                        "Усі категорії",
                        size="1",
                        weight=rx.cond(all_active, "bold", "medium"),
                        flex="1",
                        min_width="0",
                    ),
                    rx.badge(
                        CatalogSidebarState.products_count.to_string(),
                        variant="soft",
                        color_scheme=rx.cond(all_active, "blue", "gray"),
                        size="1",
                    ),
                    spacing="2",
                    align="center",
                    width="100%",
                ),
                padding="0.35em 0.6em",
                cursor="pointer",
                background_color=rx.cond(all_active, rx.color("accent", 4), "transparent"),
                border_left=rx.cond(
                    all_active,
                    f"3px solid {rx.color('accent', 9)}",
                    "3px solid transparent",
                ),
                _hover={"background_color": rx.color("accent", 3)},
                on_click=CatalogSidebarState.select_category("all"),
                width="100%",
            ),
            rx.foreach(CatalogSidebarState.visible_category_nodes, _category_tree_row),
            rx.cond(
                CatalogSidebarState.get_user_actions.contains(Action.CATEGORIES_CREATE),
                rx.box(
                    rx.button(
                        rx.icon("plus", size=13),
                        "Додати категорію",
                        variant="ghost",
                        color_scheme="blue",
                        size="1",
                        type="button",
                        width="100%",
                        justify="start",
                        on_click=lambda: CatalogSidebarState.open_add_category(None),
                    ),
                    padding="0.2em 0.4em 0.4em 0.4em",
                    width="100%",
                ),
            ),
            spacing="0",
            align="stretch",
            width="100%",
            background_color=rx.color("gray", 2),
            border_top=f"1px solid {rx.color('gray', 5)}",
            border_bottom=f"1px solid {rx.color('gray', 5)}",
        ),
    )

    return rx.cond(
        can_see_block,
        rx.vstack(header_row, tree_box, spacing="0", align="stretch", width="100%"),
        rx.fragment(),
    )


def _dictionaries_subgroup() -> rx.Component:
    expanded = AppState.expanded_groups.contains("Довідники")
    visible = CatalogSidebarState.get_user_actions.contains(
        Action.PAYMENT_TYPE_LIST
    ) | CatalogSidebarState.get_user_actions.contains(Action.NDS_RATES_LIST)

    header_row = rx.box(
        rx.hstack(
            rx.icon("book-open", size=15, color=rx.color("accent", 11)),
            rx.text("Довідники", size="2", weight="medium", color=rx.color("accent", 11)),
            rx.spacer(),
            rx.icon(
                "chevron-right",
                size=15,
                color=rx.color("accent", 11),
                transform=rx.cond(expanded, "rotate(90deg)", "rotate(0deg)"),
                transition="transform 0.15s ease",
            ),
            align="center",
            spacing="2",
            width="100%",
        ),
        padding="0.55em 0.75em",
        background_color=rx.color("accent", 3),
        cursor="pointer",
        _hover={"background_color": rx.color("accent", 4)},
        on_click=AppState.toggle_group("Довідники"),
        width="100%",
    )

    children_box = rx.box(
        rx.vstack(
            _nav_item(
                "Типи оплат",
                "credit-card",
                routes.CATALOG_PAYMENT_TYPES,
                count_var=CatalogSidebarState.payment_types_count,
                required_action=Action.PAYMENT_TYPE_LIST,
                indent=True,
            ),
            _nav_item(
                "Ставки ПДВ",
                "percent",
                routes.CATALOG_NDS_RATES,
                count_var=CatalogSidebarState.nds_rates_count,
                required_action=Action.NDS_RATES_LIST,
                indent=True,
            ),
            spacing="0",
            width="100%",
        ),
        max_height=rx.cond(expanded, "200px", "0px"),
        overflow="hidden",
        transition="max-height 0.2s ease",
        width="100%",
    )

    return rx.cond(
        visible,
        rx.vstack(header_row, children_box, spacing="0", width="100%"),
        rx.fragment(),
    )


def category_crud_dialog() -> rx.Component:
    form_body = rx.vstack(
        rx.text("*Назва", size="2", weight="medium"),
        controls.input_field(
            value=CatalogSidebarState.cat_title,
            on_change=CatalogSidebarState.set_cat_title,
            placeholder="Назва категорії",
            disabled=~CatalogSidebarState.can_save_category,
            width="100%",
        ),
        rx.text("Батьківська категорія", size="2", weight="medium"),
        rx.select.root(
            rx.select.trigger(
                placeholder="Без батьківської категорії",
                width="100%",
                disabled=~CatalogSidebarState.can_save_category,
            ),
            rx.select.content(
                rx.select.item("Без батьківської категорії", value=NONE),
                rx.foreach(
                    CatalogSidebarState.cat_parent_options,
                    lambda opt: rx.select.item(opt[1], value=opt[0]),
                ),
                width="100%",
            ),
            value=CatalogSidebarState.cat_parent_id,
            on_change=CatalogSidebarState.set_cat_parent_id,
            disabled=~CatalogSidebarState.can_save_category,
        ),
        rx.text("Опис", size="2", weight="medium"),
        controls.text_area_field(
            value=CatalogSidebarState.cat_description,
            on_change=CatalogSidebarState.set_cat_description,
            placeholder="Опис категорії",
            disabled=~CatalogSidebarState.can_save_category,
            width="100%",
        ),
        spacing="2",
        width="100%",
    )

    footer_row = rx.hstack(
        rx.cond(
            (CatalogSidebarState.cat_dialog_mode == "edit")
            & CatalogSidebarState.get_user_actions.contains(Action.CATEGORIES_DELETE),
            rx.button(
                rx.icon("trash-2", size=14),
                "Видалити",
                variant="soft",
                color_scheme="red",
                size="2",
                type="button",
                on_click=CatalogSidebarState.request_delete_category,
            ),
        ),
        rx.spacer(),
        controls.dialog_cancel_button(
            "Закрити",
            on_click=CatalogSidebarState.set_cat_dialog_open(False),
        ),
        rx.cond(
            CatalogSidebarState.can_save_category,
            controls.dialog_confirm_button(
                "Зберегти",
                on_click=CatalogSidebarState.save_category,
            ),
        ),
        spacing="3",
        align="center",
        width="100%",
        padding_top="0.75em",
    )

    return rx.fragment(
        rx.dialog.root(
            rx.dialog.content(
                controls.dialog_heading(
                    rx.cond(
                        CatalogSidebarState.cat_dialog_mode == "add",
                        "Створення категорії",
                        "Налаштування категорії",
                    )
                ),
                rx.tabs.root(
                    rx.cond(
                        CatalogSidebarState.cat_dialog_mode == "edit",
                        rx.tabs.list(
                            rx.tabs.trigger("Інформація", value="info"),
                            rx.cond(
                                CatalogSidebarState.get_user_actions.contains(
                                    Action.CATEGORIES_HISTORY
                                ),
                                rx.tabs.trigger("Історія змін", value="history"),
                            ),
                            margin_bottom="0.75rem",
                        ),
                    ),
                    rx.tabs.content(
                        rx.vstack(form_body, footer_row, spacing="2", width="100%"),
                        value="info",
                    ),
                    rx.tabs.content(
                        rx.vstack(
                            rx.scroll_area(
                                history_block(CatalogSidebarState),
                                scrollbars="vertical",
                                max_height="22rem",
                                width="100%",
                            ),
                            controls.dialog_footer(
                                controls.dialog_cancel_button(
                                    "Закрити",
                                    on_click=CatalogSidebarState.set_cat_dialog_open(False),
                                ),
                            ),
                            spacing="2",
                            width="100%",
                        ),
                        value="history",
                    ),
                    value=CatalogSidebarState.cat_dialog_tab,
                    on_change=CatalogSidebarState.set_cat_dialog_tab,
                    width="100%",
                ),
                width="32em",
                max_width="95vw",
            ),
            open=CatalogSidebarState.cat_dialog_open,
            on_open_change=CatalogSidebarState.set_cat_dialog_open,
        ),
        catalog_ui.safe_delete_dialog(
            is_open=CatalogSidebarState.cat_delete_open,
            on_open_change=CatalogSidebarState.set_cat_delete_open,
            title="Видалення категорії ТМЦ",
            item_name=CatalogSidebarState.cat_title,
            can_delete=CatalogSidebarState.cat_delete_allowed,
            blocked_reason=CatalogSidebarState.cat_delete_reason,
            on_confirm=CatalogSidebarState.confirm_delete_category,
        ),
    )


def catalog_sidebar() -> rx.Component:
    """Інтегрована бічна панель розділу «Каталог» у рідному каркасі section_sidebar."""
    return rx.box(
        rx.vstack(
            rx.heading(
                "Меню",
                size="6",
                color=rx.color("accent", 3),
                bg=rx.color("accent", 9),
                height="40px",
                text_align="center",
                line_height="40px",
                width="100%",
                flex_shrink="0",
            ),
            rx.cond(
                CatalogSidebarState.has_catalog_overview_access,
                _nav_item(
                    "Огляд каталогу",
                    "layout-grid",
                    routes.CATALOG,
                    active_cond=CatalogSidebarState.current_path == routes.CATALOG,
                ),
            ),
            _products_with_tree_block(),
            _nav_item(
                "Власники ТМЦ",
                "user-round",
                routes.CATALOG_OWNERS,
                count_var=CatalogSidebarState.owners_count,
                required_action=Action.OWNERS_LIST,
            ),
            _nav_item(
                "Об'єкти підприємства",
                "warehouse",
                routes.CATALOG_STORAGES,
                count_var=CatalogSidebarState.storages_count,
                required_action=Action.STORAGE_LIST,
            ),
            _nav_item(
                "Клієнти",
                "users",
                routes.CATALOG_CLIENTS,
                count_var=CatalogSidebarState.clients_count,
                required_action=Action.CLIENT_LIST,
            ),
            _nav_item(
                "Постачальники",
                "truck",
                routes.CATALOG_SUPPLIERS,
                count_var=CatalogSidebarState.suppliers_count,
                required_action=Action.SUPPLIERS_LIST,
            ),
            _dictionaries_subgroup(),
            spacing="0",
            align_items="stretch",
            width="100%",
            min_width="0",
        ),
        category_crud_dialog(),
        on_mount=CatalogSidebarState.ensure_loaded,
        border_radius="1em 1em 5px 5px",
        background_color=rx.color("gray", 4),
        overflow_y="auto",
        overflow_x="hidden",
        padding="0",
        width="100%",
        height="fit-content",
        max_height="100%",
    )
