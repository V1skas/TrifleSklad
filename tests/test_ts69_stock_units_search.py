from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.services.reports.stock import StockReportService
from TrifleSklad.declared import StorageType
from TrifleSklad.states.stock_report import StockReportState
from tests.conftest import make_unit


def test_get_stock_units_search_by_catalog_title_matches_grouped(
    session: Session, rx_session, catalog, places
):
    _, device = catalog
    warehouse, _, _, owner, _ = places

    mikrotik = models.ProductCatalog(
        title="MikroTik Router",
        unit="шт",
        divisible=False,
        uniq=True,
        capacity=0,
        count=0,
    )
    session.add(mikrotik)
    session.commit()

    u1 = make_unit(session, mikrotik, warehouse, owner, count=1.0, serial="")
    u2 = make_unit(session, mikrotik, warehouse, owner, count=1.0, serial="SN-100")
    u3 = make_unit(session, mikrotik, warehouse, owner, count=1.0, serial="SN-200")
    # Удалённая единица не должна попадать ни в grouped, ни в units
    make_unit(session, mikrotik, warehouse, owner, count=1.0, serial="SN-DEL", is_deleted=True)

    # Поиск по названию каталога в другом регистре
    grouped = StockReportService().get_stock_grouped(search="mikrotik")
    assert len(grouped) == 1
    assert grouped[0][0] == mikrotik.id
    assert grouped[0][4] == 3

    units = StockReportService().get_stock_units(catalog_id=mikrotik.id, search="mikrotik")
    assert len(units) == grouped[0][4]
    assert {u.id for u in units} == {u1.id, u2.id, u3.id}

    # Проверка кириллической позиции из фикстуры catalog («Роутер»)
    d1 = make_unit(session, device, warehouse, owner, count=1.0, serial="DEV-1")
    d2 = make_unit(session, device, warehouse, owner, count=1.0, serial="")
    grouped_cyr = StockReportService().get_stock_grouped(search="оутер")
    assert len(grouped_cyr) == 1
    assert grouped_cyr[0][0] == device.id
    assert grouped_cyr[0][4] == 2

    units_cyr = StockReportService().get_stock_units(catalog_id=device.id, search="оутер")
    assert len(units_cyr) == grouped_cyr[0][4]
    assert {u.id for u in units_cyr} == {d1.id, d2.id}


def test_get_stock_units_search_by_serial_and_id_narrows_units(
    session: Session, rx_session, places
):
    warehouse, _, _, owner, _ = places

    switch = models.ProductCatalog(
        title="Cisco Switch",
        unit="шт",
        divisible=False,
        uniq=True,
        capacity=0,
        count=0,
    )
    session.add(switch)
    session.commit()

    u1 = make_unit(session, switch, warehouse, owner, count=1.0, serial="AA-111")
    u2 = make_unit(session, switch, warehouse, owner, count=1.0, serial="BB-222")

    # Поиск по серийному номеру (не совпадает с названием каталога)
    grouped_sn = StockReportService().get_stock_grouped(search="bb-222")
    assert len(grouped_sn) == 1
    assert grouped_sn[0][4] == 1

    units_sn = StockReportService().get_stock_units(catalog_id=switch.id, search="bb-222")
    assert len(units_sn) == grouped_sn[0][4] == 1
    assert [u.id for u in units_sn] == [u2.id]

    # Поиск по ID единицы
    grouped_id = StockReportService().get_stock_grouped(search=str(u1.id))
    assert len(grouped_id) == 1
    assert grouped_id[0][4] == 1

    units_id = StockReportService().get_stock_units(catalog_id=switch.id, search=str(u1.id))
    assert len(units_id) == grouped_id[0][4] == 1
    assert [u.id for u in units_id] == [u1.id]


def test_get_stock_units_parity_with_all_filters(
    session: Session, rx_session, places
):
    warehouse, warehouse2, site, owner, owner2 = places

    item = models.ProductCatalog(
        title="Optical Transceiver",
        unit="шт",
        divisible=False,
        uniq=True,
        capacity=0,
        count=0,
    )
    session.add(item)
    session.commit()

    u_wh1_o1_inc = make_unit(session, item, warehouse, owner, count=1.0, serial="S1")
    u_wh1_o1_exc = make_unit(session, item, warehouse, owner, count=1.0, serial="S2")
    u_wh1_o1_exc.excluded_from_accounting = True
    u_wh2_o2_inc = make_unit(session, item, warehouse2, owner2, count=1.0, serial="S3")
    u_site_o1_inc = make_unit(session, item, site, owner, count=1.0, serial="S4")
    session.add(u_wh1_o1_exc)
    session.commit()

    filter_cases = [
        (
            {"search": "optical", "storage_id": warehouse.id},
            {u_wh1_o1_inc.id, u_wh1_o1_exc.id},
        ),
        (
            {"search": "optical", "owner_id": owner.id},
            {u_wh1_o1_inc.id, u_wh1_o1_exc.id, u_site_o1_inc.id},
        ),
        (
            {"search": "optical", "exclude_types": [StorageType.TECHNICAL_SITE]},
            {u_wh1_o1_inc.id, u_wh1_o1_exc.id, u_wh2_o2_inc.id},
        ),
        (
            {"search": "optical", "accounting": "included"},
            {u_wh1_o1_inc.id, u_wh2_o2_inc.id, u_site_o1_inc.id},
        ),
        (
            {"search": "optical", "accounting": "excluded"},
            {u_wh1_o1_exc.id},
        ),
        (
            {
                "search": "optical",
                "storage_id": warehouse.id,
                "owner_id": owner.id,
                "exclude_types": [StorageType.TECHNICAL_SITE],
                "accounting": "included",
            },
            {u_wh1_o1_inc.id},
        ),
    ]

    for kwargs, expected_ids in filter_cases:
        grouped = StockReportService().get_stock_grouped(catalog_id=item.id, **kwargs)
        units = StockReportService().get_stock_units(catalog_id=item.id, **kwargs)
        assert len(grouped) == 1
        assert grouped[0][4] == len(expected_ids)
        assert len(units) == grouped[0][4]
        assert {u.id for u in units} == expected_ids


def test_stock_report_state_load_units_with_search_and_filters(
    session: Session, rx_session, places
):
    warehouse, _, site, owner, owner2 = places

    item = models.ProductCatalog(
        title="Patch Cord",
        unit="шт",
        divisible=False,
        uniq=True,
        capacity=0,
        count=0,
    )
    session.add(item)
    session.commit()

    u1 = make_unit(session, item, warehouse, owner, count=1.0, serial="PC-1")
    u2 = make_unit(session, item, warehouse, owner, count=1.0, serial="")
    u_exc = make_unit(session, item, warehouse, owner, count=1.0, serial="PC-EXC")
    u_exc.excluded_from_accounting = True
    session.add(u_exc)
    # Не должны пройти по фильтрам owner / exclude_site
    make_unit(session, item, warehouse, owner2, count=1.0, serial="PC-O2")
    make_unit(session, item, site, owner, count=1.0, serial="PC-SITE")
    session.commit()

    state = StockReportState()
    state.search_text = "patch"
    state.filter_storage = str(warehouse.id)
    state.filter_owner = str(owner.id)
    state.exclude_site = True
    state.filter_accounting = "included"

    state._reload()
    assert len(state.rows) == 1
    assert state.rows[0][0] == item.id
    assert state.rows[0][3] == "2"

    state._load_units(item.id, item.title)
    assert len(state.unit_rows) == 2
    assert {row[0] for row in state.unit_rows} == {str(u1.id), str(u2.id)}
