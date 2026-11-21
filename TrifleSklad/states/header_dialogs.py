import reflex as rx

from TrifleSklad import routes
from TrifleSklad.declared.changelog import LATEST_VERSION
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.feedback import FeedbackService
from TrifleSklad.states.app import AppState


class HeaderDialogsState(AppState):
    is_changelog_open: bool = False
    last_seen_version: str = rx.LocalStorage("", name="trifle_last_seen_version")

    is_feedback_open: bool = False
    feedback_text: str = ""
    is_sending_feedback: bool = False

    @rx.var
    def has_unread_changelog(self) -> bool:
        return self.last_seen_version != LATEST_VERSION

    @rx.event
    def open_changelog(self):
        self.is_changelog_open = True
        self.last_seen_version = LATEST_VERSION

    @rx.event
    def close_changelog(self):
        self.is_changelog_open = False

    @rx.event
    def set_changelog_open(self, value: bool):
        self.is_changelog_open = value
        if value:
            self.last_seen_version = LATEST_VERSION

    @rx.event
    def open_feedback(self):
        self.feedback_text = ""
        self.is_feedback_open = True

    @rx.event
    def close_feedback(self):
        self.is_feedback_open = False

    @rx.event
    def set_feedback_open(self, value: bool):
        self.is_feedback_open = value

    @rx.event
    def set_feedback_text(self, value: str):
        self.feedback_text = value

    @rx.event
    def send_feedback(self):
        if not self._ensure_session():
            yield rx.redirect(routes.LOGIN)
            return
        if not self.feedback_text.strip():
            yield rx.toast.warning("Введіть текст повідомлення!")
            return

        self.is_sending_feedback = True
        yield
        try:
            FeedbackService.send_feedback(self.user.login, self.feedback_text)
            self.feedback_text = ""
            self.is_feedback_open = False
            self.is_sending_feedback = False
            yield rx.toast.success("Повідомлення надіслано! Дякуємо за зворотний зв'язок.")
        except ServiceError as e:
            self.is_sending_feedback = False
            yield rx.toast.warning(str(e))
        except Exception:
            self.is_sending_feedback = False
            yield rx.toast.error("Під час надсилання повідомлення сталася помилка.")
