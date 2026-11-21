from typing import Dict

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.actions import Action
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.states.app import AppState


class SettingsState(AppState):
    in_process: bool = False

    show_smtp_password: bool = False
    show_telegram_token: bool = False
    is_reset_dialog_open: bool = False
    restart_required_notice: bool = False

    # Безпека та регламент
    session_timeout_minutes: str = "60"
    movement_full_edit_window_days: str = "30"
    audit_unit_lines_limit: str = "50"

    # Пагінація списків
    default_page_size: str = "20"
    selector_page_size: str = "30"

    # Пошта (SMTP)
    smtp_enabled: bool = False
    smtp_host: str = ""
    smtp_port: str = "587"
    smtp_security: str = "tls"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""

    # Telegram
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @rx.var
    def can_edit(self) -> bool:
        return self.auth_token is not None and Action.SETTINGS_EDIT.value in self.user_actions

    @rx.event
    def set_session_timeout_minutes(self, value: str):
        self.session_timeout_minutes = value

    @rx.event
    def set_movement_full_edit_window_days(self, value: str):
        self.movement_full_edit_window_days = value

    @rx.event
    def set_audit_unit_lines_limit(self, value: str):
        self.audit_unit_lines_limit = value

    @rx.event
    def set_default_page_size(self, value: str):
        self.default_page_size = value

    @rx.event
    def set_selector_page_size(self, value: str):
        self.selector_page_size = value

    @rx.event
    def set_smtp_enabled(self, value: bool):
        self.smtp_enabled = value

    @rx.event
    def set_smtp_host(self, value: str):
        self.smtp_host = value

    @rx.event
    def set_smtp_port(self, value: str):
        self.smtp_port = value

    @rx.event
    def set_smtp_security(self, value: str):
        self.smtp_security = value

    @rx.event
    def set_smtp_username(self, value: str):
        self.smtp_username = value

    @rx.event
    def set_smtp_password(self, value: str):
        self.smtp_password = value

    @rx.event
    def set_smtp_from_email(self, value: str):
        self.smtp_from_email = value

    @rx.event
    def set_telegram_enabled(self, value: bool):
        self.telegram_enabled = value

    @rx.event
    def set_telegram_bot_token(self, value: str):
        self.telegram_bot_token = value

    @rx.event
    def set_telegram_chat_id(self, value: str):
        self.telegram_chat_id = value

    @rx.event
    def toggle_smtp_password(self):
        if self.has_permission(Action.SETTINGS_EDIT):
            self.show_smtp_password = not self.show_smtp_password

    @rx.event
    def toggle_telegram_token(self):
        if self.has_permission(Action.SETTINGS_EDIT):
            self.show_telegram_token = not self.show_telegram_token

    @rx.event
    def open_reset_dialog(self):
        if self.has_permission(Action.SETTINGS_EDIT):
            self.is_reset_dialog_open = True

    @rx.event
    def close_reset_dialog(self):
        self.is_reset_dialog_open = False

    @rx.event
    def set_reset_dialog_open(self, value: bool):
        self.is_reset_dialog_open = value

    def _apply_raw(self, raw: Dict[str, str]) -> None:
        self.session_timeout_minutes = raw.get("session_timeout_minutes", "60")
        self.movement_full_edit_window_days = raw.get("movement_full_edit_window_days", "30")
        self.audit_unit_lines_limit = raw.get("audit_unit_lines_limit", "50")
        self.default_page_size = raw.get("default_page_size", "20")
        self.selector_page_size = raw.get("selector_page_size", "30")
        self.smtp_enabled = raw.get("smtp_enabled", "false") == "true"
        self.smtp_host = raw.get("smtp_host", "")
        self.smtp_port = raw.get("smtp_port", "587")
        self.smtp_security = raw.get("smtp_security", "tls")
        self.smtp_username = raw.get("smtp_username", "")
        self.smtp_password = raw.get("smtp_password", "")
        self.smtp_from_email = raw.get("smtp_from_email", "")
        self.telegram_enabled = raw.get("telegram_enabled", "false") == "true"
        self.telegram_bot_token = raw.get("telegram_bot_token", "")
        self.telegram_chat_id = raw.get("telegram_chat_id", "")

    def _collect_payload(self) -> Dict[str, object]:
        return {
            "session_timeout_minutes": self.session_timeout_minutes,
            "movement_full_edit_window_days": self.movement_full_edit_window_days,
            "audit_unit_lines_limit": self.audit_unit_lines_limit,
            "default_page_size": self.default_page_size,
            "selector_page_size": self.selector_page_size,
            "smtp_enabled": self.smtp_enabled,
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_security": self.smtp_security,
            "smtp_username": self.smtp_username,
            "smtp_password": self.smtp_password,
            "smtp_from_email": self.smtp_from_email,
            "telegram_enabled": self.telegram_enabled,
            "telegram_bot_token": self.telegram_bot_token,
            "telegram_chat_id": self.telegram_chat_id,
        }

    @rx.event
    def on_load(self):
        guard = self.access_guard_any(Action.SETTINGS_VIEW, Action.SETTINGS_EDIT)
        if guard is not None:
            yield guard
            return
        try:
            self.in_process = True
            self.show_smtp_password = False
            self.show_telegram_token = False
            self.is_reset_dialog_open = False
            self.restart_required_notice = False
            self._apply_raw(SettingsService.get_all_raw())
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час завантаження налаштувань сталася помилка.")

    @rx.event
    def on_save(self):
        if not self._ensure_session():
            yield rx.redirect(routes.LOGIN)
            return
        if not self.has_permission(Action.SETTINGS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        try:
            self.in_process = True
            actor = self.user.login if self.user is not None else None
            restart_keys = SettingsService.save_many(self._collect_payload(), actor_login=actor)
            self._apply_raw(SettingsService.get_all_raw())
            self.show_smtp_password = False
            self.show_telegram_token = False
            self.restart_required_notice = bool(restart_keys)
            self.refresh_feedback_available()
            self.in_process = False
            yield rx.toast.success("Налаштування збережено!")
            if restart_keys:
                yield rx.toast.warning(
                    "Частина змінених налаштувань потребує перезапуску сервера для застосування."
                )
        except ServiceError as e:
            self.in_process = False
            yield rx.toast.warning(str(e))
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час збереження налаштувань сталася помилка.")

    @rx.event
    def confirm_reset(self):
        if not self._ensure_session():
            yield rx.redirect(routes.LOGIN)
            return
        if not self.has_permission(Action.SETTINGS_EDIT):
            yield rx.toast.error("У Вас немає дозволу на виконання цієї дії!")
            return
        try:
            self.in_process = True
            actor = self.user.login if self.user is not None else None
            restart_keys = SettingsService.reset_to_defaults(actor_login=actor)
            self._apply_raw(SettingsService.get_all_raw())
            self.is_reset_dialog_open = False
            self.show_smtp_password = False
            self.show_telegram_token = False
            self.restart_required_notice = bool(restart_keys)
            self.refresh_feedback_available()
            self.in_process = False
            yield rx.toast.success("Налаштування скинуто до стандартних!")
            if restart_keys:
                yield rx.toast.warning(
                    "Частина скинутих налаштувань потребує перезапуску сервера для застосування."
                )
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час скидання налаштувань сталася помилка.")
