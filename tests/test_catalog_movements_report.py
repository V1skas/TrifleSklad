import csv
import io
import pytest
from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.services.reports.catalog_movements import CatalogMovementsReportService
from TrifleSklad.declared import MovementsStatus, MovementsType
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState
from tests.conftest import make_movement, make_unit


def test_catalog_movement_stats_and_prices(session: Session, rx_session, catalog, places):
    cable, device = catalog
    warehouse, warehouse2, site, owner, _ = places

    # 1. Постачання
    unit_cable = make_unit(session, cable, warehouse, owner, count=100.0)
    unit_device = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-01")

    m_adm = make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_cable],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-01",
        price=120.0,
    )
    # Друге постачання кабелю з іншою ціною
    unit_cable2 = make_unit(session, cable, warehouse, owner, count=50.0)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_cable2],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-10",
        price=150.0,
    )

    # Постачання роутера
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_device],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-02",
        price=800.0,
    )

    # Скасоване постачання (не повинно враховуватись)
    unit_canceled = make_unit(session, cable, warehouse, owner, count=30.0)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_canceled],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-15",
        status=MovementsStatus.CANCELED,
        price=200.0,
    )

    # 2. Видача кабелю
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit_cable],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        date="2026-08-12",
    )

    # Перевірка get_catalog_admission_prices
    prices = CatalogMovementsReportService().get_catalog_admission_prices([cable.id, device.id])
    cable_prices = [p for p, _ in prices.get(cable.id, [])]
    assert cable_prices == [150.0, 120.0]  # Найсвіжіша першою, скасована (200.0) відсутня

    device_prices = [p for p, _ in prices.get(device.id, [])]
    assert device_prices == [800.0]

    # Перевірка get_catalog_movement_stats
    stats = CatalogMovementsReportService().get_catalog_movement_stats([cable.id, device.id])

    cable_stats = stats.get(cable.id, {})
    assert cable_stats.get(MovementsType.ADMISSION) == (2, 150.0)  # 2 одиниці, 100 + 50 = 150 м
    assert cable_stats.get(MovementsType.ISSUE) == (1, 100.0)

    device_stats = stats.get(device.id, {})
    assert device_stats.get(MovementsType.ADMISSION) == (1, 1.0)


def test_get_movements_by_catalog_and_csv(session: Session, rx_session, catalog, places, monkeypatch):
    cable, _ = catalog
    warehouse, _, site, owner, _ = places

    unit = make_unit(session, cable, warehouse, owner, count=100.0)
    m_adm = make_movement(
        session,
        MovementsType.ADMISSION,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-01",
        price=120.0,
    )

    worker = models.Worker(fio="Іваненко І.І.")
    session.add(worker)
    session.commit()

    m_iss = make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        date="2026-08-05",
    )
    issue_extra = models.Issue(id=m_iss.id, id_recipient=worker.id)
    session.add(issue_extra)
    session.commit()

    # Перевірка CatalogMovementsReportService.get_movements_by_catalog
    total_pages, lines = CatalogMovementsReportService().get_movements_by_catalog(cable.id, limit=None)
    assert len(lines) == 2

    # Останній за id першим: видача, потім постачання
    iss_line, adm_line = lines[0], lines[1]
    assert iss_line.movement.id == m_iss.id
    assert iss_line.recipient == "Іваненко І.І."
    assert adm_line.movement.id == m_adm.id
    assert adm_line.price == 120.0
    assert adm_line.line_cost == 120.0

    # Перевірка роботи State та експорту CSV
    state = CatalogMovementsReportState()
    state.selected_catalog_id = cable.id
    state.selected_title = cable.title
    state._load_movements(cable.id, cable.title)

    assert state.dialog_unit == "м"
    assert state.dialog_delivered == "1 бух (100 м)"
    assert state.dialog_issued == "1 бух (100 м)"
    assert state.dialog_price_history == "120.00 грн"
    assert len(state.movement_rows) == 2
    # Перевіряємо колонку кількості (індекс 5) та вартості одиниці (індекс 6) в movement_rows
    assert state.movement_rows[0][5] == "1 бух (100 м)"
    assert state.movement_rows[1][5] == "1 бух (100 м)"
    assert state.movement_rows[0][6] == "—"  # Видача — прочерк
    assert state.movement_rows[1][6] == "120.00"  # Постачання — 120.00

    # Тест експорту CSV
    event_spec = state.export_csv()
    assert event_spec is not None


def test_split_unit_amount_reconstruction_and_positions_count(session: Session, rx_session, catalog, places):
    from TrifleSklad.dao.product import ProductDao

    cable, _ = catalog
    warehouse, _, site, owner, _ = places

    # 1. Постачання бухти 100 м
    parent_unit = make_unit(session, cable, warehouse, owner, count=100.0)
    m_adm = make_movement(
        session,
        MovementsType.ADMISSION,
        [parent_unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-01",
        price=100.0,
    )
    # Додамо другу позицію того ж каталогу в це ж постачання (як для ТМЦ без фікс. ємності)
    extra_unit = make_unit(session, cable, warehouse, owner, count=50.0)
    extra_pos = models.MovementProductsCatalog(
        id_movement=m_adm.id,
        id_product_catalog=cable.id,
        count=1,
        price=100.0,
    )
    session.add(extra_pos)
    session.flush()
    session.add(models.MovementProducts(id_movement_product=extra_pos.id, id_product=extra_unit.id))
    session.commit()

    # 2. Відділяємо 40 м від першої бухти під видачу (залишок батька стає 60 м)
    child_unit = ProductDao.split(session, parent_unit.id, 40.0)
    session.commit()
    m_iss = make_movement(
        session,
        MovementsType.ISSUE,
        [child_unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        date="2026-08-05",
    )

    # Перевіряємо, що кількість позицій у діалозі дорівнює кількості рядків (2 у постачанні + 1 у видачі = 3)
    count_items = CatalogMovementsReportService().get_movements_by_catalog_count(cable.id)
    _, lines = CatalogMovementsReportService().get_movements_by_catalog(cable.id, limit=None)
    assert count_items == len(lines) == 3

    # Перевіряємо реконструкцію обсягу першої бухти на момент постачання (має бути 100 м, а не поточні 60 м)
    adm_lines = [l for l in lines if l.movement.id == m_adm.id]
    amounts = sorted(l.amount for l in adm_lines)
    assert amounts == [50.0, 100.0]


def test_movement_type_filter_and_export_all_csv(session: Session, rx_session, catalog, places, monkeypatch):
    cable, device = catalog
    warehouse, _, site, owner, _ = places

    unit_cable = make_unit(session, cable, warehouse, owner, count=100.0)
    unit_device = make_unit(session, device, warehouse, owner, count=1.0, serial="SN-10")

    # 1. Постачання кабелю та роутера
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_cable],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-01",
        price=120.0,
    )
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit_device],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-08-02",
        price=800.0,
    )

    # 2. Видача лише кабелю
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit_cable],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        date="2026-08-05",
    )

    state = CatalogMovementsReportState()
    state._reload()
    assert len(state.rows) == 2

    # Вмикаємо фільтр лише за типом «Видача» (ISSUE)
    state.set_movement_type(MovementsType.ISSUE, True)
    assert state.selected_movement_types == [MovementsType.ISSUE]
    # У головній таблиці залишається лише кабель (бо роутер мав тільки постачання)
    assert len(state.rows) == 1
    assert state.rows[0][0] == cable.id
    assert state.rows[0][4] == "0"     # Поставлено під фільтром ISSUE = 0
    assert state.rows[0][5] == "100"   # Видано = 100 м
    assert state.rows[0][10] == "1"    # Кількість рухів під фільтром = 1

    # Перевіряємо, що діалог по каталогу також враховує фільтр за типом руху
    state.open_movements(cable.id, cable.title)
    assert len(state.movement_rows) == 1
    assert state.movement_rows[0][1] == "Видача"
    assert state.dialog_delivered == "0 бух (0 м)"
    assert state.dialog_issued == "1 бух (100 м)"

    # Перехоплюємо rx.download, щоб перевірити вміст CSV
    captured = {}

    def fake_download(*, data, filename, mime_type):
        captured["data"] = data
        captured["filename"] = filename
        captured["mime_type"] = mime_type
        return ("download", filename)

    monkeypatch.setattr("reflex.download", fake_download)

    # Експорт усіх позицій із активним фільтром ISSUE
    state.export_all_csv()
    csv_content = captured["data"].lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(csv_content), delimiter=";"))
    assert rows[0] == [
        "Дата",
        "Тип руху",
        "Найменування",
        "Місце відправлення",
        "Відправник",
        "Місце отримання",
        "Отримувач",
        "Кількість",
        "Вартість одиниці",
        "Загальна вартість у постачанні",
    ]
    assert len(rows) == 2  # заголовок + 1 рядок видачі кабелю
    assert rows[1][1] == "Видача"
    assert rows[1][2] == cable.title
    assert rows[1][7] == "100"

    # Скидаємо фільтри — у зведеному CSV мають бути всі 3 рухи обох позицій,
    # згруповані за назвою ТМЦ та відсортовані за датою від найсвіжішої до найстарішої
    state.reset_filters()
    assert state.selected_movement_types == []
    state.export_all_csv()
    csv_all = captured["data"].lstrip("\ufeff")
    all_rows = list(csv.reader(io.StringIO(csv_all), delimiter=";"))
    assert len(all_rows) == 4  # заголовок + 3 рухи
    # Кабель (2 рухи) перед Роутером (1 рух) за алфавітом
    assert [r[2] for r in all_rows[1:]] == [cable.title, cable.title, device.title]
    # Всередині групи кабелю: спочатку свіжіша дата (2026-08-05), потім старіша (2026-08-01)
    assert all_rows[1][0] == "2026-08-05"
    assert all_rows[2][0] == "2026-08-01"
    assert all_rows[3][0] == "2026-08-02"


