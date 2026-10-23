import reflex as rx

from TrifleSklad import routes
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.user import UserService
from TrifleSklad.states.app import AppState


class ProfileState(AppState):
    in_process: bool = False

    profile_login: str = ""
    worker_fio: str = ""
    position: str = ""
    phone_number: str = ""

    current_password: str = ""
    new_password: str = ""
    confirm_password: str = ""

    @rx.event
    def set_worker_fio(self, value: str):
        self.worker_fio = value

    @rx.event
    def set_phone_number(self, value: str):
        self.phone_number = value

    @rx.event
    def set_current_password(self, value: str):
        self.current_password = value

    @rx.event
    def set_new_password(self, value: str):
        self.new_password = value

    @rx.event
    def set_confirm_password(self, value: str):
        self.confirm_password = value

    @rx.event
    def on_load(self):
        if not self._ensure_session():
            yield rx.redirect(routes.LOGIN)
            return
        try:
            self.in_process = True
            user = UserService().get_by_login(self.user.login)
            if user is None:
                self.in_process = False
                yield rx.redirect(routes.LOGIN)
                return
            self.profile_login = user.login or ""
            if user.worker:
                self.worker_fio = user.worker.fio or ""
                self.position = user.worker.position or ""
                self.phone_number = user.worker.phone_number or ""
            else:
                self.worker_fio = ""
                self.position = ""
                self.phone_number = ""
            self.current_password = ""
            self.new_password = ""
            self.confirm_password = ""
            self.in_process = False
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")

    @rx.event
    def on_save(self):
        if not self._ensure_session():
            yield rx.redirect(routes.LOGIN)
            return

        fio_clean = self.worker_fio.strip()
        if not fio_clean:
            yield rx.toast.warning("Вкажіть ПІБ співробітника!")
            return

        has_password_change = bool(self.current_password or self.new_password or self.confirm_password)
        if has_password_change:
            if not self.current_password:
                yield rx.toast.warning("Вкажіть поточний пароль!")
                return
            if not self.new_password:
                yield rx.toast.warning("Вкажіть новий пароль!")
                return
            if not self.confirm_password:
                yield rx.toast.warning("Підтвердіть новий пароль!")
                return
            if self.new_password != self.confirm_password:
                yield rx.toast.warning("Новий пароль та підтвердження не співпадають!")
                return

        try:
            self.in_process = True
            updated_user = UserService().update_profile(
                login=self.user.login,
                fio=fio_clean,
                phone_number=self.phone_number,
                current_password=self.current_password,
                new_password=self.new_password,
            )
            self.user = updated_user
            if updated_user.worker:
                self.fio = updated_user.worker.fio
                self.worker_fio = updated_user.worker.fio
                self.phone_number = updated_user.worker.phone_number or ""
                self.position = updated_user.worker.position or ""
            self.current_password = ""
            self.new_password = ""
            self.confirm_password = ""
            self.in_process = False
            yield rx.toast.success("Інформацію профілю оновлено!")
        except ServiceError as e:
            self.in_process = False
            yield rx.toast.warning(str(e))
        except Exception:
            self.in_process = False
            yield rx.toast.error("Під час виконання запиту сталася помилка. Спробуйте знову.")
