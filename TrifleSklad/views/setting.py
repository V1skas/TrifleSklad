import reflex as rx

from TrifleSklad import routes
from TrifleSklad.declared.settings import SETTINGS_BY_KEY
from TrifleSklad.states.setting import SettingsState
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls
from TrifleSklad.views.templates.layouts import (
    header_subpage,
    page_wrapper,
    titled_section,
)


def _setting_header(key: str) -> rx.Component:
    spec = SETTINGS_BY_KEY[key]
    title_items = [rx.text(spec.title, weight="medium")]
    if spec.requires_restart:
        title_items.append(
            rx.badge("Потребує перезапуску", color_scheme="amber", variant="soft", size="1")
        )
    return rx.vstack(
        rx.hstack(*title_items, align="center", spacing="2", wrap="wrap"),
        rx.text(spec.description, size="1", color_scheme="gray"),
        spacing="1",
        align="start",
        width="100%",
    )


def _int_field(key: str, value, on_change) -> rx.Component:
    spec = SETTINGS_BY_KEY[key]
    return rx.vstack(
        _setting_header(key),
        controls.input_field(
            type="number",
            value=value,
            on_change=on_change,
            min=spec.min_value,
            max=spec.max_value,
            disabled=~SettingsState.can_edit,
            width="100%",
        ),
        spacing="2",
        align="stretch",
        width="100%",
    )


def _str_field(key: str, value, on_change, placeholder: str = "") -> rx.Component:
    return rx.vstack(
        _setting_header(key),
        controls.input_field(
            value=value,
            on_change=on_change,
            placeholder=placeholder,
            disabled=~SettingsState.can_edit,
            width="100%",
        ),
        spacing="2",
        align="stretch",
        width="100%",
    )


def _secret_field(key: str, value, on_change, show_var, on_toggle, placeholder: str = "") -> rx.Component:
    return rx.vstack(
        _setting_header(key),
        rx.hstack(
            controls.input_field(
                type=rx.cond(show_var, "text", "password"),
                value=value,
                on_change=on_change,
                placeholder=placeholder,
                disabled=~SettingsState.can_edit,
                flex="1",
                min_width="0",
            ),
            rx.cond(
                SettingsState.can_edit,
                rx.button(
                    rx.cond(show_var, rx.icon("eye-off", size=16), rx.icon("eye", size=16)),
                    variant="soft",
                    color_scheme="gray",
                    size="2",
                    type="button",
                    on_click=on_toggle,
                ),
            ),
            spacing="2",
            align="center",
            width="100%",
        ),
        spacing="2",
        align="stretch",
        width="100%",
    )


def _switch_field(key: str, checked, on_change) -> rx.Component:
    return rx.hstack(
        rx.switch(
            checked=checked,
            on_change=on_change,
            disabled=~SettingsState.can_edit,
        ),
        _setting_header(key),
        align="start",
        spacing="3",
        width="100%",
    )


def _select_field(key: str, value, on_change) -> rx.Component:
    spec = SETTINGS_BY_KEY[key]
    return rx.vstack(
        _setting_header(key),
        rx.select.root(
            rx.select.trigger(width="100%"),
            rx.select.content(
                *[
                    rx.select.item(label, value=opt_val)
                    for opt_val, label in (spec.options or ())
                ],
            ),
            value=value,
            on_change=on_change,
            disabled=~SettingsState.can_edit,
        ),
        spacing="2",
        align="stretch",
        width="100%",
    )


def _restart_notice() -> rx.Component:
    return rx.cond(
        SettingsState.restart_required_notice,
        rx.box(
            rx.hstack(
                rx.icon("triangle-alert", size=18, color=rx.color("amber", 11), flex_shrink="0"),
                rx.text(
                    "Частина змінених налаштувань позначена як «Потребує перезапуску» — для їх застосування перезапустіть сервер.",
                    size="2",
                    weight="medium",
                    color=rx.color("amber", 11),
                ),
                spacing="2",
                align="center",
            ),
            padding="0.75rem 1rem",
            border_radius="0.5rem",
            background_color=rx.color("amber", 2),
            border=f"1px solid {rx.color('amber', 6)}",
            width="100%",
        ),
    )


def _readonly_notice() -> rx.Component:
    return rx.cond(
        ~SettingsState.can_edit,
        rx.box(
            rx.hstack(
                rx.icon("info", size=18, color=rx.color("accent", 11), flex_shrink="0"),
                rx.text(
                    "Режим перегляду: у Вас немає права на зміну глобальних налаштувань.",
                    size="2",
                    weight="medium",
                    color=rx.color("accent", 11),
                ),
                spacing="2",
                align="center",
            ),
            padding="0.75rem 1rem",
            border_radius="0.5rem",
            background_color=rx.color("accent", 2),
            border=f"1px solid {rx.color('accent', 6)}",
            width="100%",
        ),
    )


def _reset_confirm_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            controls.dialog_heading("Скидання налаштувань"),
            rx.vstack(
                rx.text(
                    "Ви впевнені, що бажаєте скинути всі глобальні налаштування до стандартних значень? Усі введені параметри (у т.ч. SMTP та Telegram) буде очищено.",
                    size="2",
                ),
                controls.dialog_footer(
                    controls.dialog_cancel_button(
                        "Скасувати",
                        on_click=SettingsState.close_reset_dialog,
                    ),
                    controls.dialog_confirm_button(
                        "Скинути",
                        color_scheme="red",
                        on_click=SettingsState.confirm_reset,
                    ),
                ),
                spacing="3",
                width="100%",
            ),
            width="30em",
        ),
        open=SettingsState.is_reset_dialog_open,
        on_open_change=SettingsState.set_reset_dialog_open,
    )


def settings_page_content() -> rx.Component:
    return rx.vstack(
        _readonly_notice(),
        _restart_notice(),
        titled_section(
            "Безпека та регламент",
            _int_field(
                "session_timeout_minutes",
                SettingsState.session_timeout_minutes,
                SettingsState.set_session_timeout_minutes,
            ),
            _int_field(
                "movement_full_edit_window_days",
                SettingsState.movement_full_edit_window_days,
                SettingsState.set_movement_full_edit_window_days,
            ),
            _int_field(
                "audit_unit_lines_limit",
                SettingsState.audit_unit_lines_limit,
                SettingsState.set_audit_unit_lines_limit,
            ),
        ),
        titled_section(
            "Пагінація списків",
            _int_field(
                "default_page_size",
                SettingsState.default_page_size,
                SettingsState.set_default_page_size,
            ),
            _int_field(
                "selector_page_size",
                SettingsState.selector_page_size,
                SettingsState.set_selector_page_size,
            ),
        ),
        titled_section(
            "Пошта (SMTP)",
            _switch_field(
                "smtp_enabled",
                SettingsState.smtp_enabled,
                SettingsState.set_smtp_enabled,
            ),
            _str_field(
                "smtp_host",
                SettingsState.smtp_host,
                SettingsState.set_smtp_host,
                placeholder="smtp.example.com",
            ),
            _int_field(
                "smtp_port",
                SettingsState.smtp_port,
                SettingsState.set_smtp_port,
            ),
            _select_field(
                "smtp_security",
                SettingsState.smtp_security,
                SettingsState.set_smtp_security,
            ),
            _str_field(
                "smtp_username",
                SettingsState.smtp_username,
                SettingsState.set_smtp_username,
                placeholder="noreply@example.com",
            ),
            _secret_field(
                "smtp_password",
                SettingsState.smtp_password,
                SettingsState.set_smtp_password,
                SettingsState.show_smtp_password,
                SettingsState.toggle_smtp_password,
            ),
            _str_field(
                "smtp_from_email",
                SettingsState.smtp_from_email,
                SettingsState.set_smtp_from_email,
                placeholder="TrifleSklad <noreply@example.com>",
            ),
        ),
        titled_section(
            "Telegram",
            _switch_field(
                "telegram_enabled",
                SettingsState.telegram_enabled,
                SettingsState.set_telegram_enabled,
            ),
            _secret_field(
                "telegram_bot_token",
                SettingsState.telegram_bot_token,
                SettingsState.set_telegram_bot_token,
                SettingsState.show_telegram_token,
                SettingsState.toggle_telegram_token,
                placeholder="123456789:ABCDEF...",
            ),
            _str_field(
                "telegram_chat_id",
                SettingsState.telegram_chat_id,
                SettingsState.set_telegram_chat_id,
                placeholder="-1001234567890",
            ),
        ),
        align="stretch",
        spacing="3",
        width="100%",
    )


@require_login
def settings_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Глобальні налаштування",
            rx.cond(
                SettingsState.can_edit,
                controls.button_secondary(
                    "Скинути до стандартних",
                    on_click=SettingsState.open_reset_dialog,
                ),
            ),
            rx.cond(
                SettingsState.can_edit,
                controls.button_primary("Зберегти", on_click=SettingsState.on_save),
            ),
            left=controls.button_back(routes.ADMIN, label="Повернутись"),
            width="100%",
        ),
        rx.fragment(
            rx.skeleton(settings_page_content(), loading=SettingsState.in_process, height="100%"),
            _reset_confirm_dialog(),
        ),
        on_mount=SettingsState.on_load,
    )
