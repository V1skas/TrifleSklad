import reflex as rx
from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.actions import Action
from TrifleSklad.declared import MovementsStatus, MovementsType
from TrifleSklad.services.setting import SettingsService
from TrifleSklad.states.app import AppState
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState
from TrifleSklad.states.stock_by_date_report import StockByDateReportState
from TrifleSklad.states.stock_report import StockReportState
from tests.conftest import make_movement, make_unit


def _make_authorized_state(state_cls, *actions: Action):
    """Створює зв'язку (AppState, SubState) з авторизованою сесією та правами,
    як у реальному дереві станів Reflex."""
    root = rx.State(_reflex_internal_init=True)
    app = root.get_substate(AppState.get_full_name().split("."))
    app.auth_token = models.AuthToken(token="test-token", id_user="admin", expires_at=9999999999)
    app.user = models.User(login="admin", id_worker=1, salt="s", password_hash="h")
    app.user_actions = [a.value for a in actions]
    state = root.get_substate(state_cls.get_full_name().split("."))
    return app, state


def test_stock_report_dialog_survives_double_on_load_and_reloads_data(
    session: Session, rx_session, catalog, places
):
    _, device = catalog
    warehouse, _, _, owner, _ = places

    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-1")
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-2")

    app, state = _make_authorized_state(StockReportState, Action.REPORTS_STOCK)
    list(state.on_load())

    # Відкриваємо діалог одиниць і переходимо на картку одиниці
    state.open_units(device.id, device.title)
    assert state.is_units_open is True
    assert len(state.unit_rows) == 2

    state.open_unit_view(str(u1.id))
    assert state._keep_dialog_on_return is True

    # Імітуємо зміни на цільовій сторінці: оновили серійник і додали нову одиницю
    u1.serial_number = "SN-1-EDITED"
    session.add(u1)
    session.commit()
    u3 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-3")

    # Повернення назад: подвійний виклик on_load (app.add_page on_load + page_wrapper on_mount)
    list(state.on_load())
    list(state.on_load())

    assert state.is_units_open is True
    assert state.selected_catalog_id == device.id
    assert {r[0] for r in state.unit_rows} == {str(u1.id), str(u2.id), str(u3.id)}
    assert "SN-1-EDITED" in {r[1] for r in state.unit_rows}

    # Явне закриття діалогу скидає збереження
    state.set_units_open(False)
    assert state.is_units_open is False
    assert state._keep_dialog_on_return is False

    # Перехід з меню навігації (menu_nav_seq зріс у AppState) закриває діалог при вході у звіт
    state.open_units(device.id, device.title)
    state.open_unit_view(str(u1.id))
    app.mark_menu_navigation()
    list(state.on_load())

    assert state.is_units_open is False
    assert state._keep_dialog_on_return is False


def test_stock_by_date_two_level_dialog_survives_double_on_load_and_reloads(
    session: Session, rx_session, catalog, places
):
    _, device = catalog
    warehouse, warehouse2, _, owner, _ = places

    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SBD-1")
    u2 = make_unit(session, device, warehouse2, owner, count=1.0, serial="SBD-2")

    make_movement(
        session,
        MovementsType.ADMISSION,
        [u1],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-06-01",
    )
    make_movement(
        session,
        MovementsType.ADMISSION,
        [u2],
        destination_storage=warehouse2,
        destination_owner=owner,
        date="2026-06-01",
    )

    app, state = _make_authorized_state(StockByDateReportState, Action.REPORTS_STOCK_BY_DATE)
    list(state.on_load())
    state.target_date = "2026-06-10"
    state._reload()

    # Відкриваємо 1-й рівень (склади) і 2-й рівень (одиниці на складі)
    state.open_storages(device.id, device.title)
    state.open_units(warehouse.id, warehouse.title)
    assert state.is_storages_open is True
    assert state.is_units_open is True
    assert [r[1] for r in state.unit_rows] == ["SBD-1"]

    # Перехід на картку одиниці з 2-го діалогу
    state.open_unit_view(str(u1.id))

    # Змінюємо серійник у БД
    u1.serial_number = "SBD-1-UPDATED"
    session.add(u1)
    session.commit()

    # Подвійний on_load при поверненні назад
    list(state.on_load())
    list(state.on_load())

    assert state.is_storages_open is True
    assert state.is_units_open is True
    assert state.selected_catalog_id == device.id
    assert state.selected_storage_id == warehouse.id
    assert len(state.storage_rows) == 2
    assert [r[1] for r in state.unit_rows] == ["SBD-1-UPDATED"]

    # Перехід через меню закриває обидва рівні діалогу
    app.mark_menu_navigation()
    list(state.on_load())
    assert state.is_storages_open is False
    assert state.is_units_open is False
    assert state._keep_dialog_on_return is False


def test_catalog_movements_dialog_survives_double_on_load_with_pagination(
    session: Session, rx_session, catalog, places, monkeypatch
):
    _, device = catalog
    warehouse, _, _, owner, _ = places

    # 3 рухи з лімітом 2 на сторінку → 2 сторінки в діалозі
    monkeypatch.setattr(SettingsService, "get_int", staticmethod(lambda key: 2))

    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="CM-1")
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="CM-2")
    u3 = make_unit(session, device, warehouse, owner, count=1.0, serial="CM-3")

    m1 = make_movement(
        session,
        MovementsType.ADMISSION,
        [u1],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-06-01",
        status=MovementsStatus.CREATED,
    )
    make_movement(
        session,
        MovementsType.ADMISSION,
        [u2],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-06-02",
        status=MovementsStatus.CREATED,
    )
    make_movement(
        session,
        MovementsType.ADMISSION,
        [u3],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-06-03",
        status=MovementsStatus.CREATED,
    )

    app, state = _make_authorized_state(CatalogMovementsReportState, Action.REPORTS_CATALOG_MOVEMENTS)
    list(state.on_load())

    # Відкриваємо діалог рухів і переходимо на 2-гу сторінку
    state.open_movements(device.id, device.title)
    assert state.is_movements_open is True
    assert state._dialog_current_page == 1
    assert state._dialog_all_pages == 2
    assert len(state.movement_rows) == 2

    state.dialog_page_increment()
    assert state._dialog_current_page == 2
    assert len(state.movement_rows) == 1
    assert state.movement_rows[0][0] == str(m1.id)

    # Перехід на перегляд руху зі сторінки 2
    state.open_movement_view(state.movement_rows[0][8])

    # Змінюємо статус руху на цільовій сторінці
    m1.status = MovementsStatus.CLOSED
    session.add(m1)
    session.commit()

    # Подвійний on_load при поверненні назад — сторінка 2 і оновлений статус збережені
    list(state.on_load())
    list(state.on_load())

    assert state.is_movements_open is True
    assert state._dialog_current_page == 2
    assert len(state.movement_rows) == 1
    assert state.movement_rows[0][0] == str(m1.id)
    assert state.movement_rows[0][7] == "Закрито"

    # Якщо рух на 2-й сторінці скасовано і ввімкнено exclude_canceled — сторінка
    # коректно обмежується до 1-ї, а діалог лишається відкритим
    m1.status = MovementsStatus.CANCELED
    session.add(m1)
    session.commit()
    state.exclude_canceled = True
    list(state.on_load())

    assert state.is_movements_open is True
    assert state._dialog_current_page == 1
    assert state._dialog_all_pages == 1
    assert len(state.movement_rows) == 2

    # Перехід через меню закриває діалог і скидає сторінку
    app.mark_menu_navigation()
    list(state.on_load())
    assert state.is_movements_open is False
    assert state._dialog_current_page == 1
    assert state._keep_dialog_on_return is False
