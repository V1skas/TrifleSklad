import csv
import io
from sqlmodel import Session

from TrifleSklad.services.reports import (
    CatalogMovementsReportService,
    StockByDateReportService,
    StockReportService,
    UnitsReportService,
)
from TrifleSklad.declared import MovementsType
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState
from TrifleSklad.states.stock_by_date_report import StockByDateReportState
from tests.conftest import make_movement, make_unit


def test_stock_report_accounting_filter(session: Session, rx_session, catalog, places):
    cable, device = catalog
    warehouse, _, _, owner, _ = places

    # Создаем 2 роутера: один в учете, один исключен из учета
    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-INC")
    u1.excluded_from_accounting = False
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-EXC")
    u2.excluded_from_accounting = True
    session.add(u1)
    session.add(u2)
    session.commit()

    # Проверка StockReportService.get_stock_grouped
    grouped_all = StockReportService().get_stock_grouped(catalog_id=device.id, accounting="all")
    assert len(grouped_all) == 1
    assert grouped_all[0][4] == 2  # 2 единицы

    grouped_inc = StockReportService().get_stock_grouped(catalog_id=device.id, accounting="included")
    assert len(grouped_inc) == 1
    assert grouped_inc[0][4] == 1  # 1 единица

    grouped_exc = StockReportService().get_stock_grouped(catalog_id=device.id, accounting="excluded")
    assert len(grouped_exc) == 1
    assert grouped_exc[0][4] == 1  # 1 единица

    # Проверка StockReportService.get_stock_units
    units_all = StockReportService().get_stock_units(catalog_id=device.id, accounting="all")
    assert len(units_all) == 2

    units_inc = StockReportService().get_stock_units(catalog_id=device.id, accounting="included")
    assert len(units_inc) == 1
    assert units_inc[0].id == u1.id

    units_exc = StockReportService().get_stock_units(catalog_id=device.id, accounting="excluded")
    assert len(units_exc) == 1
    assert units_exc[0].id == u2.id


def test_units_report_accounting_filter(session: Session, rx_session, catalog, places):
    cable, device = catalog
    warehouse, _, _, owner, _ = places

    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-U1")
    u1.excluded_from_accounting = False
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-U2")
    u2.excluded_from_accounting = True
    session.add(u1)
    session.add(u2)
    session.commit()

    # get_units_count
    cnt_all = UnitsReportService().get_units_count(catalog_id=device.id, accounting="all")
    cnt_inc = UnitsReportService().get_units_count(catalog_id=device.id, accounting="included")
    cnt_exc = UnitsReportService().get_units_count(catalog_id=device.id, accounting="excluded")
    assert cnt_all == 2
    assert cnt_inc == 1
    assert cnt_exc == 1

    # get_units_paginated
    _, items_inc = UnitsReportService().get_units_paginated(catalog_id=device.id, count_items=cnt_inc, accounting="included")
    assert len(items_inc) == 1
    assert items_inc[0].id == u1.id

    _, items_exc = UnitsReportService().get_units_paginated(catalog_id=device.id, count_items=cnt_exc, accounting="excluded")
    assert len(items_exc) == 1
    assert items_exc[0].id == u2.id


def test_stock_by_date_accounting_filter_and_csv(session: Session, rx_session, catalog, places, monkeypatch):
    cable, device = catalog
    warehouse, _, _, owner, _ = places

    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-D1")
    u1.excluded_from_accounting = False
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-D2")
    u2.excluded_from_accounting = True
    session.add(u1)
    session.add(u2)
    session.commit()

    make_movement(
        session,
        MovementsType.ADMISSION,
        [u1, u2],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-06-01",
    )

    # get_stock_on_date_grouped
    g_all = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-06-02", accounting="all")
    g_dev_all = [r for r in g_all if r[0] == device.id]
    assert len(g_dev_all) == 1
    assert g_dev_all[0][4] == 2  # 2 единицы

    g_inc = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-06-02", accounting="included")
    g_dev_inc = [r for r in g_inc if r[0] == device.id]
    assert len(g_dev_inc) == 1
    assert g_dev_inc[0][4] == 1  # 1 единица

    g_exc = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-06-02", accounting="excluded")
    g_dev_exc = [r for r in g_exc if r[0] == device.id]
    assert len(g_dev_exc) == 1
    assert g_dev_exc[0][4] == 1  # 1 единица

    # get_stock_on_date_by_storage
    s_inc = StockByDateReportService().get_stock_on_date_by_storage(target_date="2026-06-02", catalog_id=device.id, accounting="included")
    assert len(s_inc) == 1
    assert s_inc[0][7] == 1  # units_count = 1

    # get_stock_on_date_units
    u_inc = StockByDateReportService().get_stock_on_date_units(target_date="2026-06-02", catalog_id=device.id, storage_id=warehouse.id, accounting="included")
    assert len(u_inc) == 1
    assert u_inc[0][0] == u1.id

    u_exc = StockByDateReportService().get_stock_on_date_units(target_date="2026-06-02", catalog_id=device.id, storage_id=warehouse.id, accounting="excluded")
    assert len(u_exc) == 1
    assert u_exc[0][0] == u2.id

    # Проверка экспорта CSV через State
    captured = {}

    def mock_download(data, filename, **kwargs):
        if isinstance(data, bytes):
            data = data.decode("utf-8-sig")
        captured["data"] = data
        captured["filename"] = filename
        return None

    import reflex as rx
    monkeypatch.setattr(rx, "download", mock_download)
    monkeypatch.setattr(StockByDateReportState, "access_guard", lambda self, action: None)

    state = StockByDateReportState()
    list(state.on_load())
    state.target_date = "2026-06-02"

    # Экспорт "included"
    state.filter_accounting = "included"
    state.confirm_export_csv()
    rows_inc = list(csv.reader(io.StringIO(captured["data"])))
    # header: ["Назва позиції", "Одиниць ТМЦ", "Кількість", "Од. виміру"]
    dev_row_inc = [r for r in rows_inc if r[0] == "Роутер"]
    assert len(dev_row_inc) == 1
    assert dev_row_inc[0][1] == "1"

    # Экспорт "excluded"
    state.filter_accounting = "excluded"
    state.confirm_export_csv()
    rows_exc = list(csv.reader(io.StringIO(captured["data"])))
    dev_row_exc = [r for r in rows_exc if r[0] == "Роутер"]
    assert len(dev_row_exc) == 1
    assert dev_row_exc[0][1] == "1"

    # Экспорт модального окна "included"
    state.selected_catalog_id = device.id
    state.filter_accounting = "included"
    state.export_modal_csv()
    rows_modal = list(csv.reader(io.StringIO(captured["data"])))
    assert rows_modal[1][2] == "1"  # Усього одиниць = 1


def test_catalog_movements_accounting_filter_and_csv(session: Session, rx_session, catalog, places, monkeypatch):
    cable, device = catalog
    warehouse, _, site, owner, _ = places

    # Поступление 2 роутеров: один включен в учет, другой исключен
    u1 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-M1")
    u1.excluded_from_accounting = False
    u2 = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-M2")
    u2.excluded_from_accounting = True
    session.add(u1)
    session.add(u2)
    session.commit()

    make_movement(
        session,
        MovementsType.ADMISSION,
        [u1, u2],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-07-01",
        price=500.0,
    )

    # Статистика get_catalog_movement_stats
    stats_all = CatalogMovementsReportService().get_catalog_movement_stats([device.id], accounting="all")
    assert stats_all[device.id][MovementsType.ADMISSION] == (2, 2.0)

    stats_inc = CatalogMovementsReportService().get_catalog_movement_stats([device.id], accounting="included")
    assert stats_inc[device.id][MovementsType.ADMISSION] == (1, 1.0)

    stats_exc = CatalogMovementsReportService().get_catalog_movement_stats([device.id], accounting="excluded")
    assert stats_exc[device.id][MovementsType.ADMISSION] == (1, 1.0)

    # get_movements_by_catalog
    _, lines_inc = CatalogMovementsReportService().get_movements_by_catalog(device.id, accounting="included")
    assert len(lines_inc) == 1
    assert lines_inc[0].units == 1
    assert lines_inc[0].amount == 1.0

    _, lines_exc = CatalogMovementsReportService().get_movements_by_catalog(device.id, accounting="excluded")
    assert len(lines_exc) == 1
    assert lines_exc[0].units == 1
    assert lines_exc[0].amount == 1.0

    # Проверка экспорта CSV
    captured = {}

    def mock_download(data, filename, mime_type=None):
        if isinstance(data, bytes):
            data = data.decode("utf-8-sig")
        captured["data"] = data
        captured["filename"] = filename
        return None

    import reflex as rx
    monkeypatch.setattr(rx, "download", mock_download)
    monkeypatch.setattr(CatalogMovementsReportState, "access_guard", lambda self, action: None)

    state = CatalogMovementsReportState()
    list(state.on_load())
    state.selected_catalog_id = device.id
    state.selected_title = device.title

    # export_csv с accounting="included"
    state.filter_accounting = "included"
    state.export_csv()
    rows = list(csv.reader(io.StringIO(captured["data"]), delimiter=";"))
    # Header: ["Дата", "Тип руху", "Місце відправлення", "Відправник", "Місце отримання", "Отримувач", "Кількість", "Вартість одиниці", "Загальна вартість у постачанні"]
    data_rows = rows[1:]
    assert len(data_rows) == 1
    assert data_rows[0][6] == "1"  # Кількість

    # export_all_csv с accounting="excluded"
    state.filter_accounting = "excluded"
    state.export_all_csv()
    all_rows = list(csv.reader(io.StringIO(captured["data"]), delimiter=";"))
    data_all_rows = all_rows[1:]
    assert len(data_all_rows) == 1
    assert data_all_rows[0][7] == "1"  # Кількість (индекс 7, так как добавляется Найменування)
