"""Єдиний асинхронний комбобокс на базі rx.popover + infinite_scroll.

Замінює великі rx.select: не вантажить сотні/тисячі опцій у DOM при on_load,
підвантажує по 30 записів за запитом при відкритті, пошуку або прокрутці донизу,
підтримує клавіатурну навігацію (ArrowDown/ArrowUp/Enter/Escape) на клієнті
та сумісний із `_UNSAVED_GUARD_SCRIPT` завдяки `role="option"`.
"""

from __future__ import annotations

from typing import Any

import reflex as rx
from reflex.components.el import Div
from reflex.constants.compiler import Hooks
from reflex.vars.base import Var, VarData, get_unique_variable_name

from components.infinite_scroll import infinite_scroll
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL
from TrifleSklad.services.lookup_service import LookupOption
from TrifleSklad.views.templates import controls


class _ComboboxHookContainer(Div):
    """Контейнер усередині popover.content із клієнтським хуком фокусу та клавіатури."""

    is_open: Var[bool] = Var.create(False)

    def _exclude_props(self) -> list[str]:
        return [*super()._exclude_props(), "is_open"]

    @classmethod
    def create(cls, *children, **props):
        props.setdefault("id", get_unique_variable_name())
        props.setdefault("width", "100%")
        return super().create(*children, **props)

    def add_imports(self):
        return {"react": ["useEffect", "useRef"]}

    def add_hooks(self) -> list[str | Var]:
        ref_name = self.get_ref()
        prev_ref = f"{ref_name}_prev"
        hook_var = Var(
            f"""
const {prev_ref} = useRef(null);
useEffect(() => {{
    if (!({self.is_open})) {{
        {prev_ref}.current = null;
        return;
    }}
    const root = {ref_name}.current;
    if (!root) return;
    const justOpened = ({prev_ref}.current !== root);
    {prev_ref}.current = root;
    let raf = 0;
    let timer = 0;
    if (justOpened) {{
        const focusInput = () => {{
            if (!root.isConnected) return;
            const input = root.querySelector('input');
            if (input && document.activeElement !== input) {{
                input.focus();
                if (typeof input.select === 'function' && input.value) {{
                    input.select();
                }}
            }}
        }};
        raf = requestAnimationFrame(focusInput);
        timer = setTimeout(focusInput, 40);
    }}

    const getOptions = () => Array.from(root.querySelectorAll('[role="option"]'));

    const highlightIndex = (opts, idx, scroll) => {{
        opts.forEach((opt, i) => {{
            if (i === idx) {{
                opt.setAttribute('data-highlighted', 'true');
            }} else {{
                opt.removeAttribute('data-highlighted');
            }}
        }});
        if (scroll && idx >= 0 && idx < opts.length) {{
            opts[idx].scrollIntoView({{ block: 'nearest' }});
        }}
    }};

    const syncInitialHighlight = () => {{
        const opts = getOptions();
        if (opts.length === 0) return;
        const hasActive = opts.some((o) => o.getAttribute('data-highlighted') === 'true');
        if (!hasActive) {{
            const selectedIdx = opts.findIndex((o) => o.getAttribute('aria-selected') === 'true');
            highlightIndex(opts, selectedIdx >= 0 ? selectedIdx : 0, false);
        }}
    }};

    syncInitialHighlight();
    const observer = new MutationObserver(syncInitialHighlight);
    observer.observe(root, {{ childList: true, subtree: true }});

    const handleKeyDown = (e) => {{
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {{
            const opts = getOptions();
            if (opts.length === 0) return;
            e.preventDefault();
            const cur = opts.findIndex((o) => o.getAttribute('data-highlighted') === 'true');
            let next = 0;
            if (e.key === 'ArrowDown') {{
                next = cur < 0 ? 0 : Math.min(cur + 1, opts.length - 1);
            }} else {{
                next = cur < 0 ? opts.length - 1 : Math.max(cur - 1, 0);
            }}
            highlightIndex(opts, next, true);
        }} else if (e.key === 'Enter') {{
            const opts = getOptions();
            if (opts.length === 0) return;
            e.preventDefault();
            e.stopPropagation();
            const target = opts.find((o) => o.getAttribute('data-highlighted') === 'true') || opts[0];
            if (target) {{
                // _UNSAVED_GUARD_SCRIPT слухає pointerdown на [role="option"].
                target.dispatchEvent(new PointerEvent('pointerdown', {{ bubbles: true }}));
                target.click();
            }}
        }}
    }};

    const handleMouseOver = (e) => {{
        const opt = e.target && e.target.closest ? e.target.closest('[role="option"]') : null;
        if (!opt || !root.contains(opt)) return;
        const opts = getOptions();
        const idx = opts.indexOf(opt);
        if (idx >= 0) {{
            highlightIndex(opts, idx, false);
        }}
    }};

    root.addEventListener('keydown', handleKeyDown, true);
    root.addEventListener('mouseover', handleMouseOver);
    return () => {{
        if (raf) cancelAnimationFrame(raf);
        if (timer) clearTimeout(timer);
        observer.disconnect();
        root.removeEventListener('keydown', handleKeyDown, true);
        root.removeEventListener('mouseover', handleMouseOver);
    }};
}}, [{self.is_open}]);
""",
            _var_type="str",
            _var_data=VarData.merge(
                self.is_open._get_all_var_data(),
                VarData(position=Hooks.HookPosition.POST_TRIGGER),
            ),
        )
        return [hook_var]


def _option_row(
    state_cls,
    slot: str,
    selected_id,
    option: LookupOption,
) -> rx.Component:
    is_selected = selected_id == option.id
    return rx.box(
        rx.cond(
            is_selected,
            rx.icon("check", size=15, color=rx.color("accent", 9), flex_shrink="0"),
            rx.box(width="15px", height="15px", flex_shrink="0"),
        ),
        rx.vstack(
            rx.text(
                option.label,
                size="2",
                weight=rx.cond(is_selected, "medium", "regular"),
                width="100%",
                overflow="hidden",
                text_overflow="ellipsis",
                white_space="nowrap",
            ),
            rx.cond(
                option.subtitle != "",
                rx.text(
                    option.subtitle,
                    size="1",
                    color=rx.color("gray", 10),
                    width="100%",
                    overflow="hidden",
                    text_overflow="ellipsis",
                    white_space="nowrap",
                ),
            ),
            spacing="0",
            flex="1",
            min_width="0",
            align="start",
        ),
        class_name="trifle-combobox-option",
        role="option",
        aria_selected=is_selected,
        title=option.label,
        on_click=lambda: state_cls.lookup_select(slot, option.id, option.label),
    )


def _all_option_row(
    state_cls,
    slot: str,
    selected_id,
    all_label: str,
) -> rx.Component:
    is_selected = (selected_id == LOOKUP_ALL) | (selected_id == "")
    return rx.box(
        rx.cond(
            is_selected,
            rx.icon("check", size=15, color=rx.color("accent", 9), flex_shrink="0"),
            rx.box(width="15px", height="15px", flex_shrink="0"),
        ),
        rx.text(
            all_label,
            size="2",
            weight=rx.cond(is_selected, "medium", "regular"),
            flex="1",
            min_width="0",
        ),
        class_name="trifle-combobox-option",
        role="option",
        aria_selected=is_selected,
        on_click=lambda: state_cls.lookup_clear(slot),
    )


def async_combobox(
    state_cls,
    slot: str,
    *,
    placeholder: str = "Оберіть зі списку",
    search_placeholder: str = "Пошук…",
    all_label: str = "Усі",
    empty_label: str = "Нічого не знайдено",
    clearable: bool = False,
    disabled: Any = False,
    width: str = "100%",
    **trigger_props,
) -> rx.Component:
    """Асинхронний комбобокс із пошуком, пагінацією та клавіатурною навігацією."""
    slot_var = state_cls.lookup_slots[slot]
    disabled_var = disabled if isinstance(disabled, rx.Var) else rx.Var.create(bool(disabled))

    selected_id = rx.cond(slot_var, slot_var.selected_id, "")
    selected_label = rx.cond(slot_var, slot_var.selected_label, "")
    allow_all = rx.cond(slot_var, slot_var.allow_all, False)
    is_loading = rx.cond(slot_var, slot_var.is_loading, False)
    search_val = rx.cond(slot_var, slot_var.search, "")
    # `slot_var.items` у Reflex 0.9.6 резолвиться у метод dict.items(); читаємо індексом.
    items_var = slot_var["items"]
    has_items = rx.cond(slot_var, items_var.length() > 0, False)

    is_open = rx.cond(disabled_var, False, rx.cond(slot_var, slot_var.is_open, False))
    has_selection = (selected_id != "") & (selected_id != LOOKUP_ALL) & (selected_label != "")

    display_text = rx.cond(
        selected_label != "",
        selected_label,
        rx.cond(allow_all & (selected_id == LOOKUP_ALL), all_label, placeholder),
    )
    is_placeholder = (selected_label == "") & ~(allow_all & (selected_id == LOOKUP_ALL))

    trigger_cls = f"trifle-combobox-trigger {trigger_props.pop('class_name', '')}".strip()

    show_clear = has_selection & ~disabled_var
    if clearable:
        trigger_props.setdefault(
            "padding_right",
            rx.cond(show_clear, "2.85rem", "var(--space-2)"),
        )
    else:
        trigger_props.setdefault("width", width)

    trigger_props.setdefault("title", display_text)
    trigger_btn = rx.el.button(
        rx.text(
            display_text,
            as_="span",
            size="2",
            color=rx.cond(is_placeholder, "var(--gray-a10)", "inherit"),
            overflow="hidden",
            text_overflow="ellipsis",
            white_space="nowrap",
            flex="1",
            min_width="0",
            text_align="left",
        ),
        rx.icon("chevrons-up-down", size=14, color="var(--gray-a10)", flex_shrink="0"),
        type="button",
        disabled=disabled_var,
        class_name=trigger_cls,
        **({"width": "100%"} if clearable else {}),
        **trigger_props,
    )

    trigger_node: rx.Component = rx.popover.trigger(trigger_btn)
    if clearable:
        clear_btn = rx.cond(
            show_clear,
            rx.el.button(
                rx.icon("x", size=13),
                type="button",
                class_name="trifle-combobox-clear",
                aria_label="Очистити",
                title="Очистити",
                position="absolute",
                right="1.55rem",
                top="50%",
                transform="translateY(-50%)",
                z_index="1",
                on_click=[
                    rx.stop_propagation,
                    lambda: state_cls.lookup_clear(slot),
                ],
            ),
        )
        trigger_node = rx.box(
            trigger_node,
            clear_btn,
            position="relative",
            width=width,
            display="inline-flex",
            align_items="center",
        )

    return rx.popover.root(
        trigger_node,
        rx.popover.content(
            _ComboboxHookContainer.create(
                rx.vstack(
                    controls.search_field(
                        rx.input.slot(rx.icon("search", size=14)),
                        placeholder=search_placeholder,
                        value=search_val,
                        on_change=lambda query: state_cls.lookup_search(slot, query),
                        debounce_timeout=300,
                        auto_focus=True,
                        width="100%",
                    ),
                    infinite_scroll(
                        rx.vstack(
                            rx.cond(
                                allow_all,
                                _all_option_row(state_cls, slot, selected_id, all_label),
                            ),
                            rx.cond(
                                has_items,
                                rx.foreach(
                                    items_var,
                                    lambda opt: _option_row(state_cls, slot, selected_id, opt),
                                ),
                                rx.cond(
                                    ~is_loading,
                                    rx.center(
                                        rx.text(empty_label, size="2", color=rx.color("gray", 10)),
                                        padding="0.75rem 0.5rem",
                                        width="100%",
                                    ),
                                ),
                            ),
                            rx.cond(
                                is_loading,
                                rx.center(
                                    rx.spinner(size="2"),
                                    padding="0.5rem",
                                    width="100%",
                                ),
                            ),
                            spacing="1",
                            width="100%",
                            align="stretch",
                        ),
                        on_load_more=lambda: state_cls.lookup_load_more(slot),
                        max_height="18rem",
                        overflow_x="hidden",
                        width="100%",
                    ),
                    spacing="2",
                    width="100%",
                    align="stretch",
                ),
                is_open=is_open,
            ),
            min_width="var(--radix-popover-trigger-width)",
            width="max-content",
            max_width="min(42rem, 90vw)",
            padding="0.5rem",
        ),
        open=is_open,
        on_open_change=lambda opened: state_cls.lookup_open_change(slot, opened),
    )
