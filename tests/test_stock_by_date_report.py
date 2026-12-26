import csv
import io
from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.services.reports.stock_by_date import StockByDateReportService
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType
from TrifleSklad.states.stock_by_date_report import StockByDateReportState
from tests.conftest import grant, make_movement, make_unit


def test_stock_on_date_historical_reconstruction(
    session: Session, rx_session, catalog, places
):
    cable, device = catalog
    warehouse1, warehouse2, site, owner, _ = places

    # Додамо також неподільний витратний ТМЦ (конектори, uniq=False, divisible=False)
    connector = models.ProductCatalog(
        title="Конектор RJ-45",
        unit="шт",
        divisible=False,
        uniq=False,
        capacity=0,
        count=0,
    )
    session.add(connector)
    session.commit()

    # --- Події у хронологічному порядку ---
    # 2026-03-05: Постачання на Склад №1:
    # - 1 бухта кабелю (початково 100 м, потім 2026-03-10 від неї відріжуть 30 м і залишиться 70 м)
    # - 2 роутери (SN-1, SN-2)
    # - 2 конектори
    cable_parent = make_unit(session, cable, warehouse1, owner, count=70.0)
    router1 = make_unit(session, device, warehouse1, owner, count=1.0, serial="SN-1")
    router2 = make_unit(session, device, site, owner, count=1.0, serial="SN-2")
    conn1 = make_unit(session, connector, warehouse1, owner, count=1.0)
    conn2 = make_unit(
        session, connector, site, owner, count=1.0, is_deleted=False
    )

    make_movement(
        session,
        MovementsType.ADMISSION,
        [cable_parent, router1, router2, conn1, conn2],
        destination_storage=warehouse1,
        destination_owner=owner,
        date="2026-03-05",
    )

    # 2026-03-10: Від бухти кабелю відрізано 30 м (cable_child) і переміщено на Склад №2
    cable_child = make_unit(
        session,
        cable,
        warehouse2,
        owner,
        count=30.0,
        parent_id=cable_parent.id,
    )
    make_movement(
        session,
        MovementsType.MOVEMENT,
        [cable_child],
        incoming_storage=warehouse1,
        incoming_owner=owner,
        destination_storage=warehouse2,
        destination_owner=owner,
        date="2026-03-10",
    )

    # 2026-03-15: Видача на Площадку:
    # - router2 (унікальний -> переміщується на Площадку)
    # - conn2 (неунікальний -> також переміщується на Площадку без списання)
    make_movement(
        session,
        MovementsType.ISSUE,
        [router2, conn2],
        incoming_storage=warehouse1,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner,
        date="2026-03-15",
    )

    # 1) Перевірка ДО постачання (2026-03-01): нічого немає
    stock_before = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-03-01")
    assert stock_before == []

    # 2) Перевірка ПІСЛЯ постачання, але ДО поділу кабелю та видачі (2026-03-07):
    # Кабель: 1 бухта, 100 м (70 + 30 повернуто з дочірнього осколка!) на Складі №1
    # Конектор: 2 од., 2 шт на Складі №1
    # Роутер: 2 од., 2 шт на Складі №1
    stock_mar07 = {
        r[0]: (r[1], r[2], r[3], r[4], r[5])
        for r in StockByDateReportService().get_stock_on_date_grouped(target_date="2026-03-07")
    }
    assert stock_mar07[cable.id] == ("Кабель", "м", 100.0, 1, True)
    assert stock_mar07[connector.id] == ("Конектор RJ-45", "шт", 2.0, 2, False)
    assert stock_mar07[device.id] == ("Роутер", "шт", 2.0, 2, False)

    # На Складі №2 станом на 2026-03-07 кабелю ще немає
    assert (
        StockByDateReportService().get_stock_on_date_grouped(
            target_date="2026-03-07", storage_id=warehouse2.id
        )
        == []
    )

    # 3) Перевірка ПІСЛЯ поділу і переміщення кабелю, але ДО видачі (2026-03-12):
    # Кабель загалом: 2 одиниці ТМЦ, сумарно 100 м (70 м на Складі №1 + 30 м на Складі №2)
    stock_mar12 = {
        r[0]: (r[3], r[4])
        for r in StockByDateReportService().get_stock_on_date_grouped(target_date="2026-03-12")
    }
    assert stock_mar12[cable.id] == (100.0, 2)

    by_storage_mar12 = StockByDateReportService().get_stock_on_date_by_storage(
        target_date="2026-03-12", catalog_id=cable.id
    )
    assert [
        (r[4], r[5], r[6], r[7]) for r in by_storage_mar12
    ] == [
        (warehouse1.id, "Склад №1", 70.0, 1),
        (warehouse2.id, "Склад №2", 30.0, 1),
    ]

    # Перевірка одиниць (Модальне вікно №2) на Складі №1 станом на 2026-03-12
    units_w1 = StockByDateReportService().get_stock_on_date_units(
        target_date="2026-03-12", catalog_id=cable.id, storage_id=warehouse1.id
    )
    assert units_w1 == [(cable_parent.id, "", 70.0, "м", True)]

    # 4) Перевірка ПІСЛЯ видачі (2026-03-20):
    # Конектор conn2 і роутер router2 на Площадці -> загалом по 2 од.,
    # але якщо виключити Площадки -> по 1 од. (лише Склад №1).
    stock_mar20_all = {
        r[0]: (r[3], r[4])
        for r in StockByDateReportService().get_stock_on_date_grouped(target_date="2026-03-20")
    }
    assert stock_mar20_all[connector.id] == (2.0, 2)
    assert stock_mar20_all[device.id] == (2.0, 2)

    stock_mar20_no_sites = {
        r[0]: (r[3], r[4])
        for r in StockByDateReportService().get_stock_on_date_grouped(
            target_date="2026-03-20",
            exclude_types=[StorageType.TECHNICAL_SITE],
        )
    }
    assert stock_mar20_no_sites[connector.id] == (1.0, 1)
    assert stock_mar20_no_sites[device.id] == (1.0, 1)


def test_stock_on_date_non_serial_issue_then_return(
    session: Session, rx_session, catalog, places
):
    """Несерійний ТМЦ видано на площадку 15-го і повернуто на склад 20-го:
    станом на 17-те одиниця має реконструюватися на площадці, а не зникати."""
    cable, _ = catalog
    warehouse1, _, site, owner, _ = places

    # Поточний стан після RETURN 20-го: одиниця знову на warehouse1, is_deleted=False
    unit = make_unit(session, cable, warehouse1, owner, count=50.0, is_deleted=False)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit],
        destination_storage=warehouse1,
        destination_owner=owner,
        date="2026-03-10",
    )
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse1,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner,
        date="2026-03-15",
    )
    make_movement(
        session,
        MovementsType.RETURN,
        [unit],
        incoming_storage=site,
        destination_storage=warehouse1,
        date="2026-03-20",
    )

    units_on_site_mar17 = StockByDateReportService().get_stock_on_date_units(
        target_date="2026-03-17", catalog_id=cable.id, storage_id=site.id
    )
    assert units_on_site_mar17 == [(unit.id, "", 50.0, "м", True)]

    units_on_w1_mar17 = StockByDateReportService().get_stock_on_date_units(
        target_date="2026-03-17", catalog_id=cable.id, storage_id=warehouse1.id
    )
    assert units_on_w1_mar17 == []

    units_on_w1_mar21 = StockByDateReportService().get_stock_on_date_units(
        target_date="2026-03-21", catalog_id=cable.id, storage_id=warehouse1.id
    )
    assert units_on_w1_mar21 == [(unit.id, "", 50.0, "м", True)]


def test_stock_by_date_csv_exports(
    session: Session, rx_session, catalog, places, monkeypatch
):
    cable, device = catalog
    warehouse1, warehouse2, _, owner, _ = places

    u_cable1 = make_unit(session, cable, warehouse1, owner, count=70.0)
    u_cable2 = make_unit(
        session, cable, warehouse2, owner, count=30.0, parent_id=u_cable1.id
    )
    u_router = make_unit(
        session, device, warehouse1, owner, count=1.0, serial="R-100"
    )

    make_movement(
        session,
        MovementsType.ADMISSION,
        [u_cable1, u_router],
        destination_storage=warehouse1,
        destination_owner=owner,
        date="2026-04-01",
    )
    make_movement(
        session,
        MovementsType.MOVEMENT,
        [u_cable2],
        incoming_storage=warehouse1,
        incoming_owner=owner,
        destination_storage=warehouse2,
        destination_owner=owner,
        date="2026-04-05",
    )

    captured = {}

    def fake_download(data: bytes, filename: str):
        captured["data"] = data.decode("utf-8-sig")
        captured["filename"] = filename
        return filename

    monkeypatch.setattr("reflex.download", fake_download)

    state = StockByDateReportState()
    state.target_date = "2026-04-10"
    state.filter_category = ""
    state.filter_storage = ""
    state.search_text = ""

    # За замовчуванням увімкнені лише Склади
    assert state.include_warehouse is True
    assert state.include_site is False
    assert state.include_department is False
    assert state.include_client is False
    assert set(state._excluded_types()) == {
        StorageType.TECHNICAL_SITE,
        StorageType.DEPARTMENT,
        StorageType.CLIENT,
    }

    # 1. Експорт зі сторінки звіту БЕЗ розбивки по складах
    state.export_split_by_storage = False
    state.confirm_export_csv()

    rows_no_split = list(csv.reader(io.StringIO(captured["data"])))
    assert rows_no_split == [
        ["Назва позиції", "Одиниць ТМЦ", "Кількість", "Од. виміру"],
        ["Кабель", "2", "100", "м"],
        ["Роутер", "1", "1", "шт"],
    ]

    # 2. Експорт зі сторінки звіту З розбивкою по складах (підсумковий рядок + склади)
    state.export_split_by_storage = True
    state.confirm_export_csv()

    rows_with_split = list(csv.reader(io.StringIO(captured["data"])))
    assert rows_with_split == [
        [
            "Назва позиції",
            "Місце зберігання",
            "Одиниць ТМЦ",
            "Кількість",
            "Од. виміру",
        ],
        ["Кабель", "Усього", "2", "100", "м"],
        ["Кабель", "Склад №1", "1", "70", "м"],
        ["Кабель", "Склад №2", "1", "30", "м"],
        ["Роутер", "Усього", "1", "1", "шт"],
        ["Роутер", "Склад №1", "1", "1", "шт"],
    ]

    # 3. Прямий експорт із Першого модального вікна (для обраного ТМЦ "Кабель")
    state.selected_catalog_id = cable.id
    state.selected_catalog_title = cable.title
    state.export_modal_csv()

    rows_modal = list(csv.reader(io.StringIO(captured["data"])))
    assert rows_modal == [
        [
            "Назва позиції",
            "Місце зберігання",
            "Одиниць ТМЦ",
            "Кількість",
            "Од. виміру",
        ],
        ["Кабель", "Усього", "2", "100", "м"],
        ["Кабель", "Склад №1", "1", "70", "м"],
        ["Кабель", "Склад №2", "1", "30", "м"],
    ]


def test_stock_by_date_apply_and_reset_filters(
    session: Session, rx_session, catalog, places, monkeypatch
):
    cable, device = catalog
    warehouse1, warehouse2, _, owner, _ = places

    u_cable = make_unit(session, cable, warehouse1, owner, count=100.0)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [u_cable],
        destination_storage=warehouse1,
        destination_owner=owner,
        date="2026-05-01",
    )

    monkeypatch.setattr(StockByDateReportState, "access_guard", lambda self, action: None)
    state = StockByDateReportState()

    list(state.on_load())
    assert state.table_loading is False
    assert len(state.rows) == 1
    assert state.rows[0][1] == "Кабель"

    # Зміна дати без натискання «Застосувати» не змінює таблицю
    state.on_change_target_date("2026-04-01")
    assert state.target_date == "2026-04-01"
    assert len(state.rows) == 1  # ще стара таблиця

    # Натискання «Застосувати» (генератор із yield для скелетону)
    gen = state.apply_filters()
    next(gen)
    assert state.table_loading is True
    next(gen, None)
    # Після виконання перерахунку скелетон вимикається
    assert state.table_loading is False
    assert len(state.rows) == 0  # на 2026-04-01 поставки ще не було

    # Скидання фільтрів повертає сьогоднішню дату і перезавантажує таблицю
    reset_gen = state.reset_filters()
    next(reset_gen)
    assert state.table_loading is True
    next(reset_gen, None)
    assert state.table_loading is False
    assert len(state.rows) == 1

