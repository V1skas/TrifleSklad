"""TS-63: Тести для покращень інтерфейсу користувача:
1. Сортування по стовпцях на рівні БД у списках рухів та звітах.
2. Регістронезалежні текстові фільтри (кирилиця/українські літери) та безпека для MySQL.
3. Посторінкова підвантаження історії змін (AuditService.history_page).
4. Збереження стану діалогових вікон при переходах та поверненні назад.
"""

from datetime import datetime, timedelta
from typing import List
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.storage import StorageCreated
from TrifleSklad.dao.product_catalog import ProductCatalogDao
from TrifleSklad.services.client_issue import ClientIssueService
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.receipt import AdmissionService
from TrifleSklad.declared import MovementsStatus, MovementsType
from TrifleSklad.models import _register_sqlite_unicode_functions
from TrifleSklad.services.audit import AuditService
from TrifleSklad.services.reports.stock import StockReportService
from TrifleSklad.services.reports.units import UnitsReportService
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState
from TrifleSklad.states.stock_by_date_report import StockByDateReportState
from TrifleSklad.states.stock_report import StockReportState
from TrifleSklad.states.write_off import ViewWriteOffState
from tests.conftest import make_movement, make_unit


def test_sqlite_unicode_hook_and_mysql_safety(engine):
    # 1. Перевірка безпеки для non-sqlite DBAPI з'єднань (наприклад, PyMySQL на проді)
    mock_mysql_conn = MagicMock(spec=["cursor", "commit", "rollback"])
    # Не має методу create_function і не є sqlite3.Connection
    _register_sqlite_unicode_functions(mock_mysql_conn, None)
    assert not hasattr(mock_mysql_conn, "create_function") or not mock_mysql_conn.create_function.called

    # 2. Перевірка роботи нижнього та верхнього регістрів для українських літер у SQLite
    with Session(engine) as s:
        res_lower = s.exec(text("SELECT lower('ІВАНОВ ЄВГЕН ЇЖАК ҐРУНТ')")).scalar()
        assert res_lower == "іванов євген їжак ґрунт"

        res_upper = s.exec(text("SELECT upper('іванов євген їжак ґрунт')")).scalar()
        assert res_upper == "ІВАНОВ ЄВГЕН ЇЖАК ҐРУНТ"


def test_case_insensitive_catalog_and_contract_search(rx_session, session, places):
    cat1 = models.ProductCatalog(title="Інвертор Гібридний 5кВт", unit="шт", divisible=False, uniq=True, count=0)
    cat2 = models.ProductCatalog(title="Кабель Силовий ВВГ-П", unit="м", divisible=True, uniq=False, count=0)
    cat3 = models.ProductCatalog(title="Їжак-маркер маркувальний", unit="шт", divisible=False, uniq=False, count=0)
    session.add_all([cat1, cat2, cat3])
    session.commit()

    # Пошук за українськими літерами у різному регістрі
    _, res1_lower = ProductCatalogDao.get_page(session, search_str="інвертор")
    _, res1_upper = ProductCatalogDao.get_page(session, search_str="ІНВЕРТОР")
    assert len(res1_lower) == 1 and res1_lower[0].id == cat1.id
    assert len(res1_upper) == 1 and res1_upper[0].id == cat1.id

    _, res3_lower = ProductCatalogDao.get_page(session, search_str="їжак")
    _, res3_upper = ProductCatalogDao.get_page(session, search_str="ЇЖАК")
    assert len(res3_lower) == 1 and res3_lower[0].id == cat3.id
    assert len(res3_upper) == 1 and res3_upper[0].id == cat3.id

    # Перевірка пошуку за номером договору в ClientIssueService
    warehouse, _, _, owner, _ = places
    worker = models.Worker(id=101, fio="Петренко Петро", phone_number="123", email="p@p.com", position="Монтажник", is_default=False)
    session.add(worker)
    session.commit()

    u1 = make_unit(session, cat1, warehouse, owner, serial="SN-INV-1")
    u2 = make_unit(session, cat2, warehouse, owner, count=50)

    m1 = make_movement(session, MovementsType.CLIENT_ISSUE, [u1], incoming_storage=warehouse, incoming_owner=owner)
    m2 = make_movement(session, MovementsType.CLIENT_ISSUE, [u2], incoming_storage=warehouse, incoming_owner=owner)

    ci1 = models.ClientIssue(id=m1.id, id_recipient=worker.id, contract_number="ДОГОВІР-UA-001", installation_address="Київ")
    ci2 = models.ClientIssue(id=m2.id, id_recipient=worker.id, contract_number="договір-ua-002", installation_address="Львів")
    session.add_all([ci1, ci2])
    session.commit()

    _, ci_res_lower = ClientIssueService().get_paginated(contract_number="договір-ua-001")
    assert len(ci_res_lower) == 1 and ci_res_lower[0].id == ci1.id

    _, ci_res_upper = ClientIssueService().get_paginated(contract_number="ДОГОВІР-UA-002")
    assert len(ci_res_upper) == 1 and ci_res_upper[0].id == ci2.id


def test_database_sorting_movements(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, _, _, owner, _ = places

    u1 = make_unit(session, cable, warehouse, owner, count=10)
    u2 = make_unit(session, device, warehouse, owner, serial="SN-SORT-1")
    u3 = make_unit(session, cable, warehouse, owner, count=20)

    now = datetime.now()
    m1 = make_movement(session, MovementsType.WRITE_OFF, [u1], incoming_storage=warehouse, incoming_owner=owner)
    m1.date = now - timedelta(days=2)
    m2 = make_movement(session, MovementsType.WRITE_OFF, [u2], incoming_storage=warehouse, incoming_owner=owner)
    m2.date = now - timedelta(days=1)
    m3 = make_movement(session, MovementsType.WRITE_OFF, [u3], incoming_storage=warehouse, incoming_owner=owner)
    m3.date = now
    session.commit()

    # Сортування за id ASC / DESC
    _, items_asc = MovementService().get_by_type_paginated(MovementsType.WRITE_OFF, sort_by="id", sort_dir="asc")
    assert [m.id for m in items_asc] == [m1.id, m2.id, m3.id]

    _, items_desc = MovementService().get_by_type_paginated(MovementsType.WRITE_OFF, sort_by="id", sort_dir="desc")
    assert [m.id for m in items_desc] == [m3.id, m2.id, m1.id]

    # Сортування за датою
    _, date_asc = MovementService().get_by_type_paginated(MovementsType.WRITE_OFF, sort_by="date", sort_dir="asc")
    assert [m.id for m in date_asc] == [m1.id, m2.id, m3.id]

    _, date_desc = MovementService().get_by_type_paginated(MovementsType.WRITE_OFF, sort_by="date", sort_dir="desc")
    assert [m.id for m in date_desc] == [m3.id, m2.id, m1.id]


def test_database_sorting_admission(rx_session, session, catalog, places):
    cable, _ = catalog
    warehouse, _, _, owner, _ = places

    sup1 = models.Supplier(title="Альфа-Постач")
    sup2 = models.Supplier(title="Бета-Постач")
    pt = models.PaymentType(title="Безготівка")
    session.add_all([sup1, sup2, pt])
    session.commit()

    u1 = make_unit(session, cable, warehouse, owner, count=5)
    u2 = make_unit(session, cable, warehouse, owner, count=10)

    m1 = make_movement(session, MovementsType.ADMISSION, [u1], incoming_storage=warehouse, incoming_owner=owner)
    m2 = make_movement(session, MovementsType.ADMISSION, [u2], incoming_storage=warehouse, incoming_owner=owner)

    adm1 = models.Admission(id=m1.id, id_supplier=sup1.id, id_payment_type=pt.id, invoice_number="INV-1")
    adm2 = models.Admission(id=m2.id, id_supplier=sup2.id, id_payment_type=pt.id, invoice_number="INV-2")
    session.add_all([adm1, adm2])
    session.commit()

    _, adm_asc = AdmissionService().get_paginated(sort_by="supplier", sort_dir="asc")
    assert [a.supplier.title for a in adm_asc] == ["Альфа-Постач", "Бета-Постач"]

    _, adm_desc = AdmissionService().get_paginated(sort_by="supplier", sort_dir="desc")
    assert [a.supplier.title for a in adm_desc] == ["Бета-Постач", "Альфа-Постач"]


def test_database_sorting_reports(rx_session, session, places):
    warehouse, _, _, owner, _ = places
    cat_a = models.ProductCatalog(title="Акумулятор", unit="шт", count=100)
    cat_b = models.ProductCatalog(title="Блок живлення", unit="шт", count=50)
    cat_c = models.ProductCatalog(title="Вмикач", unit="шт", count=200)
    session.add_all([cat_a, cat_b, cat_c])
    session.commit()

    u_a = make_unit(session, cat_a, warehouse, owner, count=100, serial="SN-A")
    u_b = make_unit(session, cat_b, warehouse, owner, count=50, serial="SN-B")
    u_c = make_unit(session, cat_c, warehouse, owner, count=200, serial="SN-C")

    # get_stock_grouped
    stock_title_asc = StockReportService().get_stock_grouped(sort_by="title", sort_dir="asc")
    titles_asc = [r[1] for r in stock_title_asc if r[1] in ("Акумулятор", "Блок живлення", "Вмикач")]
    assert titles_asc == ["Акумулятор", "Блок живлення", "Вмикач"]

    stock_title_desc = StockReportService().get_stock_grouped(sort_by="title", sort_dir="desc")
    titles_desc = [r[1] for r in stock_title_desc if r[1] in ("Акумулятор", "Блок живлення", "Вмикач")]
    assert titles_desc == ["Вмикач", "Блок живлення", "Акумулятор"]

    stock_cnt_asc = StockReportService().get_stock_grouped(sort_by="total_count", sort_dir="asc")
    cnts_asc = [r[3] for r in stock_cnt_asc if r[1] in ("Акумулятор", "Блок живлення", "Вмикач")]
    assert cnts_asc == [50.0, 100.0, 200.0]

    # get_units_paginated
    _, units_ser_desc = UnitsReportService().get_units_paginated(sort_by="serial_number", sort_dir="desc")
    serials_desc = [u.serial_number for u in units_ser_desc if u.serial_number in ("SN-A", "SN-B", "SN-C")]
    assert serials_desc == ["SN-C", "SN-B", "SN-A"]


def test_audit_history_pagination(rx_session, session):
    # Створюємо 12 записів аудиту для перевірки посторінковості
    st = models.Storage(id=999, title="Склад 999", type=1)
    session.add(st)
    session.commit()

    action = StorageCreated.for_create(st, session)
    for _ in range(12):
        record_action(session, "admin", 999, action)
    session.commit()

    service = AuditService()

    # Сторінка 1: limit=5, offset=0 -> 5 записів, has_more=True, next_offset=5
    rows_p1, next_offset_p1, has_more_p1 = service.history_page("storage", 999, limit=5, offset=0)
    assert len(rows_p1) == 5
    assert has_more_p1 is True
    assert next_offset_p1 == 5

    # Сторінка 2: limit=5, offset=5 -> 5 записів, has_more=True, next_offset=10
    rows_p2, next_offset_p2, has_more_p2 = service.history_page("storage", 999, limit=5, offset=5)
    assert len(rows_p2) == 5
    assert has_more_p2 is True
    assert next_offset_p2 == 10

    # Сторінка 3: limit=5, offset=10 -> 2 записи, has_more=False, next_offset=12
    rows_p3, next_offset_p3, has_more_p3 = service.history_page("storage", 999, limit=5, offset=10)
    assert len(rows_p3) == 2
    assert has_more_p3 is False
    assert next_offset_p3 == 12


def test_dialog_retention_on_back_navigation():
    # 1. StockReportState
    state_stock = StockReportState()
    state_stock.is_units_open = True
    state_stock.selected_catalog_id = 10
    # Клік на конкретну одиницю всередині діалогу
    state_stock.open_unit_view("10")
    assert state_stock._keep_dialog_on_return is True

    # 2. StockByDateReportState захист вкладеного діалогу
    state_by_date = StockByDateReportState()
    state_by_date.is_storages_open = True
    state_by_date.is_units_open = True
    # Спроба закрити перший діалог (яка викликається Radix DismissableLayer при кліку у другий діалог)
    state_by_date.set_storages_open(False)
    # Перший діалог НЕ повинен закритися, бо відкритий другий!
    assert state_by_date.is_storages_open is True

    # Коли другий діалог закритий, перший закривається нормально
    state_by_date.is_units_open = False
    state_by_date.set_storages_open(False)
    assert state_by_date.is_storages_open is False

    # 3. CatalogMovementsReportState
    state_catalog = CatalogMovementsReportState()
    state_catalog.is_movements_open = True
    state_catalog.open_movement_view("/movements/issue/view/42")
    assert state_catalog._keep_dialog_on_return is True

    # 4. ViewWriteOffState (MovementCancelMixin)
    state_cancel = ViewWriteOffState()
    state_cancel.item = models.Movement(id=55, type=MovementsType.WRITE_OFF, status=MovementsStatus.CLOSED)
    state_cancel.open_conflict_movement("/movements/admission/view/12")
    assert 55 in state_cancel._conflict_dialog_return_ids


@pytest.mark.anyio
async def test_view_state_on_load_empty_id_safe(rx_session, session):
    from TrifleSklad.states.movements import ViewMovementsState
    from TrifleSklad.states.admission import ViewAdmissionState

    # Перевірка що виклик on_load з порожнім id не падає з ValueError (invalid literal for int(): '')
    state_m = ViewMovementsState()
    async for _ in state_m.on_load(""):
        pass
    assert state_m.item is None

    state_adm = ViewAdmissionState()
    async for _ in state_adm.on_load(""):
        pass
    assert state_adm.item.id is None


def test_multi_column_sorting_dao(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, _, _, owner, _ = places

    # Створюємо 3 рухи з однаковою датою, але різними id
    now = datetime(2026, 1, 15, 12, 0, 0)
    u1 = make_unit(session, cable, warehouse, owner, count=10)
    u2 = make_unit(session, device, warehouse, owner, serial="SN-M-1")
    u3 = make_unit(session, cable, warehouse, owner, count=20)

    m1 = make_movement(session, MovementsType.WRITE_OFF, [u1], incoming_storage=warehouse, incoming_owner=owner)
    m1.date = now
    m2 = make_movement(session, MovementsType.WRITE_OFF, [u2], incoming_storage=warehouse, incoming_owner=owner)
    m2.date = now
    m3 = make_movement(session, MovementsType.WRITE_OFF, [u3], incoming_storage=warehouse, incoming_owner=owner)
    m3.date = now + timedelta(days=1)
    session.commit()

    # Мульти-сорт: спочатку date desc, потім id asc
    _, items_multi_1 = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF,
        sort_specs=[("date", "desc"), ("id", "asc")],
    )
    assert items_multi_1[0].id == m3.id
    assert items_multi_1[1].id == m1.id
    assert items_multi_1[2].id == m2.id

    # Мульти-сорт: спочатку date desc, потім id desc
    _, items_multi_2 = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF,
        sort_specs=[("date", "desc"), ("id", "desc")],
    )
    assert items_multi_2[0].id == m3.id
    assert items_multi_2[1].id == m2.id
    assert items_multi_2[2].id == m1.id


def test_multi_sort_state_toggle_cycle(monkeypatch):
    from TrifleSklad.states.write_off import ListWriteOffState

    monkeypatch.setattr(ListWriteOffState, "_reload", lambda self: None)
    state = ListWriteOffState()

    # Початковий стан — дефолт за датою спаданням
    assert state.sort_specs == [("date", "desc")]
    assert state.has_multiple_sorts is False
    assert state.sort_directions == {"date": "desc"}
    assert state.sort_indices == {"date": 1}

    # 1. Клік на інший стовпець ("id") скидає дефолт і робить ("id", "asc")
    state.toggle_sort("id")
    assert state.sort_specs == [("id", "asc")]
    assert state.has_multiple_sorts is False
    assert state.sort_directions == {"id": "asc"}
    assert state.sort_indices == {"id": 1}

    # 2. Другий клік на "id" змінює напрямок на "desc"
    state.toggle_sort("id")
    assert state.sort_specs == [("id", "desc")]

    # 3. Клік на "status" додає його в ланцюжок: [("id", "desc"), ("status", "asc")]
    state.toggle_sort("status")
    assert state.sort_specs == [("id", "desc"), ("status", "asc")]
    assert state.has_multiple_sorts is True
    assert state.sort_directions == {"id": "desc", "status": "asc"}
    assert state.sort_indices == {"id": 1, "status": 2}

    # 4. Третій клік на "id" (коли він desc) вилучає його: лишається [("status", "asc")]
    state.toggle_sort("id")
    assert state.sort_specs == [("status", "asc")]
    assert state.has_multiple_sorts is False
    assert state.sort_directions == {"status": "asc"}
    assert state.sort_indices == {"status": 1}

    # 5. Другий клік на "status" -> "desc"
    state.toggle_sort("status")
    assert state.sort_specs == [("status", "desc")]

    # 6. Третій клік на "status" -> вилучає, повертається до дефолту [("date", "desc")]
    state.toggle_sort("status")
    assert state.sort_specs == [("date", "desc")]
    assert state.has_multiple_sorts is False

    # 7. Скидання фільтрів також скидає до дефолту
    state.sort_specs = [("date", "asc"), ("status", "desc")]
    state.reset_filters()
    assert state.sort_specs == [("date", "desc")]


