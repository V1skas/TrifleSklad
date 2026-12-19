import reflex as rx


class ReportDialogReturnMixin(rx.State, mixin=True):
    """Уніфікований механізм збереження відкритих діалогів у звітах при
    переході на детальні сторінки та поверненні назад (TS-70).

    На відміну від одноразового прапорця, який обнулявся на першому `on_load`
    (і через це повторний виклик з `on_mount=State.on_load` у `page_wrapper`
    закривав діалог), `_keep_dialog_on_return` НЕ скидається під час `on_load`.
    Скидання відбувається лише у двох випадках:
      1. Користувач явно закрив діалог (або відкрив інший) — `_clear_dialog_return()`.
      2. Користувач перейшов у звіт (чи інший розділ) через меню навігації —
         тоді `AppState.menu_nav_seq` відрізняється від збереженого `_dialog_return_nav_seq`.
    """

    _keep_dialog_on_return: bool = False
    _dialog_return_nav_seq: int = -1

    def _mark_dialog_return(self) -> None:
        """Зафіксувати перехід із відкритого діалогу звіту на детальну сторінку."""
        self._keep_dialog_on_return = True
        self._dialog_return_nav_seq = int(getattr(self, "menu_nav_seq", 0))

    def _clear_dialog_return(self) -> None:
        """Скинути режим відновлення діалогу."""
        self._keep_dialog_on_return = False
        self._dialog_return_nav_seq = -1

    def _should_keep_dialog_on_load(self) -> bool:
        """Повертає True, якщо діалог має лишатися відкритим і перечитатися в `on_load`."""
        if not self._keep_dialog_on_return:
            return False
        current_nav_seq = int(getattr(self, "menu_nav_seq", 0))
        if self._dialog_return_nav_seq != -1 and current_nav_seq != self._dialog_return_nav_seq:
            self._clear_dialog_return()
            return False
        return True
