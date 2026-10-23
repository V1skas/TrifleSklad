import reflex as rx

from TrifleSklad import routes
from TrifleSklad.states.profile import ProfileState
from TrifleSklad.views.auth import require_login
from TrifleSklad.views.templates import controls
from TrifleSklad.views.templates.layouts import (
    header_subpage,
    page_wrapper,
    titled_section,
)


def profile_page_content() -> rx.Component:
    return rx.vstack(
        titled_section(
            "Інформація",
            rx.text("Логін", weight="medium"),
            controls.input_field(value=ProfileState.profile_login, disabled=True, width="100%"),
            rx.text("*Прізвище І.Б.", weight="medium"),
            controls.input_field(
                value=ProfileState.worker_fio,
                on_change=ProfileState.set_worker_fio,
                width="100%",
            ),
            rx.text("Посада", weight="medium"),
            controls.input_field(value=ProfileState.position, disabled=True, width="100%"),
            rx.text("Телефон", weight="medium"),
            controls.input_field(
                type="tel",
                value=ProfileState.phone_number,
                on_change=ProfileState.set_phone_number,
                width="100%",
            ),
        ),
        titled_section(
            "Зміна пароля (залиште порожнім, щоб не змінювати)",
            rx.text("Поточний пароль", weight="medium"),
            controls.input_field(
                type="password",
                value=ProfileState.current_password,
                on_change=ProfileState.set_current_password,
                width="100%",
            ),
            rx.text("Новий пароль", weight="medium"),
            controls.input_field(
                type="password",
                value=ProfileState.new_password,
                on_change=ProfileState.set_new_password,
                width="100%",
            ),
            rx.text("Підтвердження нового пароля", weight="medium"),
            controls.input_field(
                type="password",
                value=ProfileState.confirm_password,
                on_change=ProfileState.set_confirm_password,
                width="100%",
            ),
        ),
        align="stretch",
        spacing="3",
        width="100%",
    )


@require_login
def profile_page() -> rx.Component:
    return page_wrapper(
        header_subpage(
            "Профіль користувача",
            controls.button_primary("Зберегти", on_click=ProfileState.on_save),
            left=controls.button_back(routes.WELCOME, label="Повернутись"),
            width="100%",
        ),
        rx.skeleton(profile_page_content(), loading=ProfileState.in_process, height="100%"),
        on_mount=ProfileState.on_load,
    )
